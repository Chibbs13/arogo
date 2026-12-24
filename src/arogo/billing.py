"""Atomic cumulative exposure accounting in the application's existing SQLite store."""

import hashlib
import json
from uuid import uuid4

from .cloud import CloudProvider
from .errors import ArogoError
from .models import AgentConfig, BudgetApproval, CloudApproval, SubscriptionApproval
from .money import MAX_NANOS, Price, nanos, usd
from .skills import split_ref

SUBSCRIPTION = "subscription"  # Stored where paid models record their price revision.


class Billing:
    def __init__(self, store, providers, skills, schemas):
        self.store = store
        self.providers = providers
        self.skills = skills
        self.schemas = schemas

    def digest(self, agent: AgentConfig) -> str:
        profile = agent.model_dump(mode="json")
        # Run spending authority is approved separately; every other profile field is bound.
        profile["limits"].pop("max_cost_usd")
        texts = []
        for ref in agent.skills:
            name, revision = split_ref(ref)
            skill = self.store.approved_skill(name, revision) if revision else self.skills.get(ref)
            if skill is None:
                raise ArogoError(
                    "skill_unavailable", "Review unavailable skills before cloud authorization."
                )
            texts.append(skill.model_dump(mode="json"))
        return hashlib.sha256(
            json.dumps([profile, texts, self.schemas(agent)], sort_keys=True).encode()
        ).hexdigest()

    def profiles(self):
        # A broken profile must not prevent other agents' local chat from opening.
        result = {}
        for agent in self.store.agents():
            try:
                result[agent.id] = self.digest(agent)
            except ArogoError:
                continue
        return result

    def offer(self, provider: str, model: str):
        adapter = self.providers.get(provider)
        if not isinstance(adapter, CloudProvider):
            raise ArogoError(
                "spending_disabled",
                "Enable an approved cloud adapter in host configuration first.",
                403,
            )
        offer = adapter.offer(model)
        if not offer.price().current():
            raise ArogoError(
                "pricing_expired",
                "Cloud price approval expired; review host pricing before authorizing again.",
                409,
            )
        return offer

    @staticmethod
    def totals(db, run_id=None) -> tuple[int, int]:
        rows = db.execute(
            "SELECT status, actual_nanos, reserved_nanos FROM cloud_attempts"
            + (" WHERE run_id=?" if run_id else ""),
            (run_id,) if run_id else (),
        ).fetchall()
        # Python integers keep even an out-of-contract provider overrun inspectable;
        # SQLite's aggregate sum can overflow before we can show the suspension.
        spent = held = 0
        for row in rows:
            if row["status"] == "settled":
                spent += row["actual_nanos"]
            elif row["status"] in {"reserved", "sent", "uncertain"}:
                held += row["reserved_nanos"]
        return spent, held

    def status(self) -> dict:
        with self.store.connect() as db:
            policy = dict(db.execute("SELECT * FROM spending_policy").fetchone())
            spent, held = self.totals(db)
            # Requests and tokens only: a plan has no per-request price Arogo could state.
            subscriptions = {
                r["provider"]: dict(r)
                for r in db.execute(
                    "SELECT a.provider, count(*) AS requests, "
                    "sum(a.status='uncertain') AS unknown_usage, "
                    "COALESCE((SELECT sum(input_tokens) FROM provider_calls c "
                    "WHERE c.provider=a.provider),0) AS input_tokens, "
                    "COALESCE((SELECT sum(output_tokens) FROM provider_calls c "
                    "WHERE c.provider=a.provider),0) AS output_tokens "
                    "FROM cloud_attempts a WHERE a.provider IN ('claude','codex') "
                    "GROUP BY a.provider"
                )
            }
            grants = {
                r["agent_id"]: dict(r) for r in db.execute("SELECT * FROM cloud_authorizations")
            }
        return {
            "limit_usd": usd(policy["limit_nanos"]),
            "spent_usd": usd(spent),
            "held_usd": usd(held),
            "available_usd": usd(max(0, policy["limit_nanos"] - spent - held)),
            "revision": policy["revision"],
            "suspended": bool(policy["suspended"]),
            "authorizations": grants,
            "subscriptions": subscriptions,
            "profiles": self.profiles(),
            "models": [
                {
                    "provider": m.provider,
                    "model": m.model,
                    "digest": m.digest(),
                    "price_revision": m.price_revision,
                    "valid_until": m.valid_until,
                    "rates_usd_per_million": m.rates.model_dump(mode="json"),
                    "current": m.price().current(),
                    "input_bound": m.context_tokens,
                    "max_output_tokens": m.max_output_tokens,
                }
                for p in self.providers.values()
                if isinstance(p, CloudProvider)
                for m in p.models.values()
            ],
        }

    @staticmethod
    def decision(db, kind, agent_id, data):
        db.execute(
            "INSERT INTO spending_decisions(kind,agent_id,decision) VALUES (?,?,?)",
            (kind, agent_id, json.dumps(data)),
        )

    def budget(self, approval: BudgetApproval):
        value = nanos(approval.limit_usd)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            policy = db.execute("SELECT * FROM spending_policy").fetchone()
            if approval.expected_revision != policy["revision"]:
                raise ArogoError(
                    "budget_changed", "Spending policy changed; reload and review it.", 409
                )
            if value < sum(self.totals(db)):
                raise ArogoError(
                    "budget_exposure", "Budget cannot be below spent plus held exposure.", 409
                )
            db.execute("UPDATE spending_policy SET limit_nanos=?,revision=revision+1", (value,))
            self.decision(db, "budget", None, approval.model_dump(mode="json"))

    def authorize(self, agent_id: str, approval: CloudApproval):
        offer = self.offer(approval.provider, approval.model)
        if approval.offer_digest != offer.digest():
            raise ArogoError(
                "pricing_changed", "Cloud model or prices changed; review the offer again.", 409
            )
        self._grant(agent_id, approval, offer)

    def authorize_subscription(self, agent_id: str, approval: SubscriptionApproval):
        self.subscription(approval.provider, approval.model)
        self._grant(agent_id, approval)

    def subscription(self, provider: str, model: str):
        adapter = self.providers.get(provider)
        if adapter is None or adapter.model_capabilities(model).cost != SUBSCRIPTION:
            raise ArogoError("provider_unavailable", "That subscription is not enabled.", 503)
        return adapter

    def _grant(self, agent_id: str, approval, offer=None):
        self.store.agent(agent_id)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            agent = AgentConfig.model_validate_json(
                db.execute("SELECT config FROM agents WHERE id=?", (agent_id,)).fetchone()[0]
            )
            if self.digest(agent) != approval.profile_digest:
                raise ArogoError(
                    "profile_changed",
                    "Agent configuration changed; review it before sharing context.",
                    409,
                )
            if db.execute(
                "SELECT 1 FROM runs WHERE agent_id=? AND status='running'", (agent_id,)
            ).fetchone():
                raise ArogoError(
                    "agent_busy", "Stop the active run before changing cloud authority.", 409
                )
            if offer:
                if agent.allowed_tools and not offer.tools:
                    raise ArogoError("unsupported_tools", "This agent requires tool calling.")
                limits = agent.limits.model_copy(update={"max_cost_usd": approval.run_limit_usd})
                agent = agent.model_copy(update={"limits": limits})
                db.execute(
                    "UPDATE agents SET config=? WHERE id=?", (agent.model_dump_json(), agent_id)
                )
            db.execute(
                "INSERT INTO cloud_authorizations VALUES (?,?,?,?,?,1) ON CONFLICT(agent_id) "
                "DO UPDATE SET provider=excluded.provider,model=excluded.model,"
                "profile_digest=excluded.profile_digest,"
                "price_revision=excluded.price_revision,active=1",
                (
                    agent_id,
                    approval.provider,
                    approval.model,
                    approval.profile_digest,
                    offer.digest() if offer else SUBSCRIPTION,
                ),
            )
            self.decision(
                db,
                "authorize_context_and_spending" if offer else "authorize_subscription",
                agent_id,
                approval.model_dump(mode="json")
                | ({"offer": offer.model_dump(mode="json")} if offer else {}),
            )

    def revoke(self, agent_id: str):
        self.store.agent(agent_id)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE cloud_authorizations SET active=0 WHERE agent_id=?", (agent_id,))
            self.decision(db, "revoke", agent_id, {})

    def check(self, agent, provider, model, db=None):
        offer = self.offer(provider, model)
        if db is None:
            with self.store.connect() as db:
                return self.check(agent, provider, model, db)
        current = self._granted(agent, provider, model, offer.digest(), db)
        if nanos(agent.limits.max_cost_usd) <= 0 or nanos(current.limits.max_cost_usd) <= 0:
            raise ArogoError("spending_disabled", "This agent's run spending limit is $0.", 403)
        return offer

    def check_subscription(self, agent, provider, model):
        self.subscription(provider, model)
        with self.store.connect() as db:
            self._granted(agent, provider, model, SUBSCRIPTION, db)

    def _granted(self, agent, provider, model, revision, db) -> AgentConfig:
        """The stored profile, when the operator's consent covers exactly this use of it."""
        grant = db.execute(
            "SELECT * FROM cloud_authorizations WHERE agent_id=?", (agent.id,)
        ).fetchone()
        current = AgentConfig.model_validate_json(
            db.execute("SELECT config FROM agents WHERE id=?", (agent.id,)).fetchone()[0]
        )
        if (
            not grant
            or not grant["active"]
            or grant["provider"] != provider
            or grant["model"] != model
            or grant["profile_digest"] != self.digest(agent)
            or self.digest(current) != self.digest(agent)
            or grant["price_revision"] != revision
        ):
            raise ArogoError(
                "cloud_authorization_required",
                "Authorize this agent's exact model, context, skills and tool results "
                "before cloud use.",
                403,
            )
        return current

    def reserve_subscription(self, agent, run_id, step, provider, model, output_bound):
        """Record the request before it is sent, so a stopped or lost one stays counted."""
        self.subscription(provider, model)
        attempt = str(uuid4())
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._granted(agent, provider, model, SUBSCRIPTION, db)
            db.execute(
                "INSERT INTO cloud_attempts(id,run_id,step,provider,model,price,input_bound,"
                "output_bound,reserved_nanos,status) VALUES (?,?,?,?,?,'{}',0,?,0,'sent')",
                (attempt, run_id, step, provider, model, output_bound),
            )
        return attempt

    def reserve(self, agent, run_id, step, provider, model, output_bound):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            offer = self.check(agent, provider, model, db)
            price = offer.price()
            amount = price.reserve(offer.context_tokens, output_bound)
            policy = db.execute("SELECT * FROM spending_policy").fetchone()
            if policy["suspended"]:
                raise ArogoError(
                    "spending_suspended",
                    "A provider exceeded approved bounds; inspect the ledger "
                    "before further cloud use.",
                    403,
                )
            if (
                amount <= 0
                or amount > MAX_NANOS
                or sum(self.totals(db)) + amount > policy["limit_nanos"]
            ):
                raise ArogoError(
                    "spending_limit",
                    "Cumulative budget cannot cover the full cloud reservation; no request sent.",
                    403,
                )
            if sum(self.totals(db, run_id)) + amount > nanos(agent.limits.max_cost_usd):
                raise ArogoError(
                    "run_spending_limit",
                    "Run spending limit cannot cover the next cloud reservation; no request sent.",
                    403,
                )
            attempt = str(uuid4())
            db.execute(
                "INSERT INTO cloud_attempts(id,run_id,step,provider,model,price,input_bound,"
                "output_bound,reserved_nanos,status) "
                "VALUES (?,?,?,?,?,?,?,?,?,'reserved')",
                (
                    attempt,
                    run_id,
                    step,
                    provider,
                    model,
                    json.dumps(price.snapshot()),
                    offer.context_tokens,
                    output_bound,
                    amount,
                ),
            )
            # Mark sent durably before yielding to HTTP. No await occurs after authorization.
            db.execute("UPDATE cloud_attempts SET status='sent' WHERE id=?", (attempt,))
            return attempt

    def uncertain(self, attempt):
        with self.store.connect() as db:
            db.execute(
                "UPDATE cloud_attempts SET status='uncertain' WHERE id=? AND status='sent'",
                (attempt,),
            )

    def settle(self, attempt, response, estimate, duration, prompt):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM cloud_attempts WHERE id=?", (attempt,)).fetchone()
            if row["status"] == "settled":
                return
            if row["price"] == "{}":  # Subscription: measured tokens, never a dollar amount.
                db.execute(
                    "UPDATE cloud_attempts SET status='settled',actual_nanos=0,request_id=? "
                    "WHERE id=?",
                    (response.request_id, attempt),
                )
                self.store.record_usage(
                    row["run_id"],
                    row["provider"],
                    row["model"],
                    response,
                    estimate,
                    duration,
                    prompt,
                    db=db,
                )
                return
            cost = Price(**json.loads(row["price"])).charge(response.usage)
            if cost > MAX_NANOS:
                db.execute("UPDATE spending_policy SET suspended=1")
                db.execute("UPDATE cloud_attempts SET status='uncertain' WHERE id=?", (attempt,))
                return
            db.execute(
                "UPDATE cloud_attempts SET status='settled',actual_nanos=?,request_id=? WHERE id=?",
                (cost, response.request_id, attempt),
            )
            self.store.record_usage(
                row["run_id"],
                row["provider"],
                row["model"],
                response,
                estimate,
                duration,
                prompt,
                cost_nanos=cost,
                db=db,
            )
            if (
                cost > row["reserved_nanos"]
                or response.usage.input_tokens > row["input_bound"]
                or response.usage.output_tokens > row["output_bound"]
            ):
                db.execute("UPDATE spending_policy SET suspended=1")
