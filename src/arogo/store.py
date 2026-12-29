import json
import sqlite3
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from .backup import before_upgrade
from .errors import ArogoError
from .instance import command
from .models import (
    AgentConfig,
    Message,
    ModelPreference,
    ProviderResponse,
    SkillDraft,
    VoicePreference,
)
from .money import usd
from .runs import VERIFY, decoded, evidence, folder
from .skills import encode, split_ref

MIGRATIONS = (
    "001_initial.sql",
    "002_agent_proposals.sql",
    "003_voice_preferences.sql",
    "004_runtime_skills.sql",
    "005_model_selection.sql",
    "006_context_starts.sql",
    "007_prompt_calibration.sql",
    "008_spending.sql",
    "009_tools.sql",
    "010_subscriptions.sql",
    "011_learning.sql",
    "012_handoffs.sql",
    "013_repeated_reviews.sql",
)


class Store:
    """Short, atomic transactions; never hold a DB transaction across inference."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise ArogoError(
                    "schema_version", "Database version unsupported; use matching Arogo."
                )
            saved = before_upgrade(path, version) if 0 < version < len(MIGRATIONS) else None
            db.execute("PRAGMA journal_mode=WAL")
            try:
                for target, name in enumerate(MIGRATIONS, start=1):
                    if version < target:
                        sql = files("arogo").joinpath(f"migrations/{name}").read_text()
                        db.executescript(
                            "BEGIN IMMEDIATE;\n" + sql + f"\nPRAGMA user_version={target};\nCOMMIT;"
                        )
            except sqlite3.Error as exc:
                if saved is None:
                    raise
                raise ArogoError(
                    "upgrade_failed",
                    f"The database upgrade did not finish: {exc}. Starting Arogo again continues "
                    f"it. Your data from before is in {saved}. To go back to it, run: "
                    f"{command()} --restore {saved.name}",
                    500,
                ) from exc

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=1)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def seed(self, config: AgentConfig) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO agents(id, config) VALUES (?, ?) ON CONFLICT(id) DO NOTHING",
                (config.id, config.model_dump_json()),
            )

    def agent(self, agent_id: str) -> AgentConfig:
        with self.connect() as db:
            row = db.execute("SELECT config FROM agents WHERE id=?", (agent_id,)).fetchone()
        if row is None:
            raise ArogoError("agent_not_found", "Agent does not exist; check GET /agents.", 404)
        return AgentConfig.model_validate_json(row["config"])

    def agents(self) -> list[AgentConfig]:
        with self.connect() as db:
            rows = db.execute("SELECT config FROM agents ORDER BY id").fetchall()
        return [AgentConfig.model_validate_json(row["config"]) for row in rows]

    def start(
        self,
        agent_id: str,
        content: str,
        learned_from: str | None = None,
        *,
        handoff_id: str | None = None,
        reviews_handoff: str | None = None,
        claim=None,
    ) -> str:
        """`claim(db)` may refuse, and commits or rolls back together with the new run."""
        run_id = str(uuid4())
        try:
            with self.connect() as db:
                if claim:
                    db.execute("BEGIN IMMEDIATE")
                    claim(db)
                db.execute(
                    "INSERT INTO runs(id, agent_id, status, learned_from, handoff_id, "
                    "reviews_handoff) VALUES (?, ?, 'running', ?, ?, ?)",
                    (run_id, agent_id, learned_from, handoff_id, reviews_handoff),
                )
                db.execute(
                    "INSERT INTO messages(agent_id, run_id, payload) VALUES (?, ?, ?)",
                    (agent_id, run_id, Message(role="user", content=content).model_dump_json()),
                )
        except sqlite3.IntegrityError as exc:
            if "runs.learned_from" in str(exc):
                raise ArogoError(
                    "already_learned", "Arogo already looked for a lesson in this reply.", 409
                ) from exc
            raise ArogoError(
                "agent_busy", "Agent already has an active run; wait and retry.", 409
            ) from exc
        return run_id

    def voice_preferences(self) -> dict[str, VoicePreference]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM voice_preferences").fetchall()
        return {
            row["agent_id"]: VoicePreference(
                voice_uri=row["voice_uri"], auto_read=bool(row["auto_read"])
            )
            for row in rows
        }

    def save_voice(self, agent_id: str, preference: VoicePreference) -> VoicePreference:
        self.agent(agent_id)
        with self.connect() as db:
            db.execute(
                "INSERT INTO voice_preferences(agent_id, voice_uri, auto_read) VALUES (?, ?, ?) "
                "ON CONFLICT(agent_id) DO UPDATE SET voice_uri=excluded.voice_uri, "
                "auto_read=excluded.auto_read",
                (agent_id, preference.voice_uri, int(preference.auto_read)),
            )
        return preference

    def append(self, agent_id: str, run_id: str, message: Message) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO messages(agent_id, run_id, payload) VALUES (?, ?, ?)",
                (agent_id, run_id, message.model_dump_json()),
            )

    def context(self, agent_id: str, run_id: str, byte_limit: int) -> tuple[Message, ...]:
        def fits(messages):
            return sum(len(m.model_dump_json().encode()) for m in messages) <= byte_limit

        return tuple(m for _, m in self.context_rows(agent_id, run_id, fits))

    def context_rows(
        self, agent_id: str, run_id: str, fits=lambda messages: True
    ) -> list[tuple[int, Message]]:
        """Model context with message IDs: history after the operator's conversation
        start, with thinking only from the current run.

        Messages before a "New conversation" boundary stay in history but are not sent.
        Earlier runs' thinking stays persisted and visible in history, but is not resent:
        chat templates such as Qwen3 do not render it, and counting it exhausted the
        conservative preflight. Current-run thinking is kept for tool-turn continuity.

        While `fits` rejects the messages, whole earlier runs are left out, oldest first,
        so tool calls stay paired with their results. They remain in history. The current
        run is always included; the caller enforces its own limits on it.

        A lesson, a handoff and the review of a handoff hold work the operator approved for one
        provider and one run. Each starts without earlier messages and is never part of a later
        context.
        """
        with self.connect() as db:
            rows = db.execute(
                """SELECT m.id, m.run_id, m.payload FROM messages m JOIN runs r ON r.id=m.run_id
                   WHERE m.agent_id=? AND (r.id=? OR (r.status='succeeded'
                       AND COALESCE(r.learned_from, r.handoff_id, r.reviews_handoff) IS NULL
                       AND (SELECT COALESCE(learned_from, handoff_id, reviews_handoff)
                            FROM runs WHERE id=?) IS NULL))
                   AND m.id > COALESCE(
                       (SELECT after_message_id FROM context_starts WHERE agent_id=m.agent_id), 0)
                   ORDER BY m.id""",
                (agent_id, run_id, run_id),
            ).fetchall()
        messages = []
        for row in rows:
            message = Message.model_validate_json(row["payload"])
            if row["run_id"] != run_id:
                message = message.model_copy(update={"thinking": None, "provider_state": None})
            messages.append((row["run_id"], row["id"], message))
        # Candidate cuts are run starts; the current run is never cut. Leaving out more
        # can only help, so binary search finds the fewest earlier runs to leave out.
        starts = [i for i, item in enumerate(messages) if i == 0 or item[0] != messages[i - 1][0]]
        low, high = 0, max(len(starts) - 1, 0)
        while low < high:
            middle = (low + high) // 2
            if fits([m for _, _, m in messages[starts[middle] :]]):
                high = middle
            else:
                low = middle + 1
        kept = messages[starts[low] :] if starts else messages
        return [(message_id, message) for _, message_id, message in kept]

    def history(
        self,
        agent_id: str,
        after_id: int = 0,
        limit: int = 100,
        *,
        latest: bool = False,
        before_id: int | None = None,
    ) -> list[dict]:
        where = "m.agent_id=? AND m.id>?"
        args = [agent_id, after_id]
        if before_id is not None:
            where += " AND m.id<?"
            args.append(before_id)
        descending = latest or before_id is not None
        direction = "DESC" if descending else "ASC"
        with self.connect() as db:
            rows = db.execute(
                "SELECT m.*, r.status AS run_status, r.error_code AS run_error_code, "
                "r.error_message AS run_error_message, r.skills AS run_skills, "
                "r.selection AS run_selection, (SELECT s.agent_id FROM runs s "
                "WHERE s.id=r.learned_from) AS learned_agent, r.handoff_id, (SELECT h.agent_id "
                "FROM handoffs h WHERE h.id=r.reviews_handoff) AS reviewed_agent, "
                "(SELECT l.status FROM runs l "
                "WHERE l.learned_from=r.id AND l.status IN ('running','succeeded')) "
                "AS lesson_status, (SELECT json_object('calls', count(*), "
                "'input_tokens', sum(input_tokens), 'output_tokens', sum(output_tokens), "
                "'estimated_input_tokens', sum(estimated_input_tokens), "
                "'duration_ms', sum(duration_ms), 'costs', json_group_array(cost_nanos)) "
                "FROM provider_calls p WHERE p.run_id=r.id) "
                "AS run_usage, (SELECT count(*) FROM cloud_attempts a WHERE a.run_id=r.id "
                "AND a.status='uncertain') AS unknown_usage, "
                "(SELECT count(*) FROM messages e JOIN runs er ON er.id=e.run_id "
                "WHERE e.agent_id=r.agent_id AND er.status='succeeded' AND e.run_id<>r.id "
                "AND COALESCE(er.learned_from, er.handoff_id, er.reviews_handoff, "
                "r.learned_from, r.handoff_id, r.reviews_handoff) IS NULL "
                "AND e.id > COALESCE((SELECT after_message_id FROM context_starts "
                "WHERE agent_id=r.agent_id), 0) AND e.id < (SELECT max(context_first_id) "
                "FROM provider_calls q WHERE q.run_id=r.id)) AS left_out, "
                "(SELECT COALESCE(sum(reserved_nanos),0) FROM cloud_attempts "
                "WHERE run_id=r.id AND status IN ('reserved','sent','uncertain')) AS held_nanos "
                "FROM messages m JOIN runs r ON r.id=m.run_id "
                f"WHERE {where} ORDER BY m.id {direction} LIMIT ?",
                (*args, limit),
            ).fetchall()
            run_ids = sorted({row["run_id"] for row in rows})
            receipts = db.execute(
                f"SELECT * FROM tool_receipts WHERE run_id IN ({','.join('?' * len(run_ids))}) "
                "ORDER BY id",
                run_ids,
            ).fetchall()
            by_run = {run_id: [] for run_id in run_ids}
            for receipt in receipts:
                by_run[receipt["run_id"]].append(receipt)
            evidences = self.evidence(db, by_run)
        if descending:
            rows.reverse()
        result = []
        for row in rows:
            usage = json.loads(row["run_usage"])
            usage["cost_usd"] = usd(sum(usage.pop("costs")))
            usage["held_usd"] = usd(row["held_nanos"])
            usage["unknown_usage"] = row["unknown_usage"]
            result.append(
                {
                    **dict(row),
                    "payload": Message.model_validate_json(row["payload"]).model_dump(),
                    "run_skills": json.loads(row["run_skills"] or "[]"),
                    "run_selection": json.loads(row["run_selection"] or "null"),
                    "run_usage": usage,
                    "run_evidence": evidences[row["run_id"]],
                }
            )
        return result

    def finish(self, run_id: str, status: str, error: ArogoError | None = None) -> None:
        with self.connect() as db:
            changed = db.execute(
                """UPDATE runs SET status=?, error_code=?, error_message=?,
                   finished_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                   WHERE id=? AND status='running'""",
                (status, error.code if error else None, error.message if error else None, run_id),
            ).rowcount
            if changed != 1:
                raise ArogoError(
                    "run_state", "Run is no longer active; inspect its durable record."
                )

    def record_usage(
        self,
        run_id: str,
        provider: str,
        model: str,
        response: ProviderResponse,
        estimated_input_tokens: int | None = None,
        duration_ms: int | None = None,
        prompt: dict | None = None,
        *,
        cost_nanos: int = 0,
        db=None,
    ) -> None:
        """Tokens are provider-reported; the estimate is the preflight bound; time is measured.

        `prompt` records the prompt key, context range and estimate basis for calibration.
        """
        prompt = prompt or {}
        if db is None:
            with self.connect() as connection:
                self.record_usage(
                    run_id,
                    provider,
                    model,
                    response,
                    estimated_input_tokens,
                    duration_ms,
                    prompt,
                    cost_nanos=cost_nanos,
                    db=connection,
                )
            return
        db.execute(
            """INSERT INTO provider_calls
                   (run_id, provider, model, request_id, input_tokens, output_tokens, cost_nanos,
                    estimated_input_tokens, duration_ms, prompt_key, context_first_id,
                    context_last_id, context_count, estimate_basis, usage_details)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id,
                provider,
                model,
                response.request_id,
                response.usage.input_tokens,
                response.usage.output_tokens,
                cost_nanos,
                estimated_input_tokens,
                duration_ms,
                prompt.get("key"),
                prompt.get("first"),
                prompt.get("last"),
                prompt.get("count"),
                prompt.get("basis"),
                response.usage.model_dump_json(),
            ),
        )

    def calibration_base(self, agent_id: str, run_id: str, prompt_key: str) -> dict | None:
        """Latest measured call with this exact prompt shape, from this run or an earlier
        succeeded run, whose whole context lies after the current conversation start.
        `latest` says no later model call followed it in its run, so the next assistant
        message of that run is its own response."""
        with self.connect() as db:
            row = db.execute(
                """SELECT p.input_tokens, p.output_tokens, p.context_first_id AS first,
                   p.context_last_id AS last, p.context_count AS count,
                   NOT EXISTS (SELECT 1 FROM provider_calls q
                               WHERE q.run_id=p.run_id AND q.id>p.id) AS latest
                   FROM provider_calls p JOIN runs r ON r.id=p.run_id
                   WHERE r.agent_id=? AND p.prompt_key=? AND (r.status='succeeded' OR r.id=?)
                   AND p.context_first_id > COALESCE(
                       (SELECT after_message_id FROM context_starts WHERE agent_id=?), 0)
                   ORDER BY p.id DESC LIMIT 1""",
                (agent_id, prompt_key, run_id, agent_id),
            ).fetchone()
        return dict(row) if row else None

    def record_selection(self, run_id: str, selection: dict) -> None:
        with self.connect() as db:
            db.execute("UPDATE runs SET selection=? WHERE id=?", (json.dumps(selection), run_id))

    def model_preference(self, agent_id: str) -> ModelPreference:
        with self.connect() as db:
            row = db.execute(
                "SELECT mode, model, provider FROM model_preferences WHERE agent_id=?", (agent_id,)
            ).fetchone()
        return ModelPreference(**dict(row)) if row else ModelPreference()

    def model_preferences(self) -> dict[str, ModelPreference]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM model_preferences").fetchall()
        return {
            r["agent_id"]: ModelPreference(mode=r["mode"], model=r["model"], provider=r["provider"])
            for r in rows
        }

    def save_model_preference(self, agent_id: str, preference: ModelPreference) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO model_preferences(agent_id, mode, model, provider) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(agent_id) DO UPDATE SET "
                "mode=excluded.mode, model=excluded.model, provider=excluded.provider",
                (agent_id, preference.mode, preference.model, preference.provider),
            )

    def model_stats(self) -> dict[str, dict]:
        """Observed performance from measured provider calls."""
        with self.connect() as db:
            rows = db.execute(
                """SELECT provider, model, count(*) AS calls, sum(output_tokens) AS output_tokens,
                   sum(duration_ms) AS duration_ms FROM provider_calls
                   WHERE duration_ms IS NOT NULL GROUP BY provider, model"""
            ).fetchall()
        return {
            f"{r['provider']}/{r['model']}": {
                "calls": r["calls"],
                "output_tokens_per_second": round(r["output_tokens"] * 1000 / r["duration_ms"], 1)
                if r["duration_ms"]
                else None,
                "mean_duration_ms": round(r["duration_ms"] / r["calls"]),
            }
            for r in rows
        }

    def receipt(
        self, run_id: str, call_id: str, tool: str, status: str, result=None, arguments=None
    ) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO tool_receipts
                   (run_id, call_id, tool, status, result, arguments, finished_at)
                   VALUES (?, ?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                   ON CONFLICT(run_id, call_id) DO UPDATE SET status=excluded.status,
                   result=excluded.result, finished_at=excluded.finished_at,
                   arguments=COALESCE(tool_receipts.arguments,excluded.arguments)""",
                (
                    run_id,
                    call_id,
                    tool,
                    status,
                    result,
                    json.dumps(arguments) if arguments is not None else None,
                ),
            )

    def dispatch_tool(self, run_id, call_id, tool, arguments=None, resources=None):
        with self.connect() as db:
            db.execute(
                "INSERT INTO tool_receipts(run_id,call_id,tool,status,version,digest,effects,"
                "arguments,resources,dispatched_at) "
                "VALUES(?,?,?,'running',?,?,?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
                (
                    run_id,
                    call_id,
                    tool.name,
                    tool.version,
                    tool.digest(),
                    tool.effects,
                    json.dumps(arguments),
                    json.dumps(resources),
                ),
            )

    def resource(self, resource_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM tool_resources WHERE id=?", (resource_id,)).fetchone()
        if row is None or not row["active"]:
            raise ArogoError(
                "resource_denied",
                "Resource is missing or revoked; ask the operator to review it.",
                403,
            )
        return dict(row) | {"config": json.loads(row["config"])}

    def resources(self):
        with self.connect() as db:
            return [
                dict(row) | {"config": json.loads(row["config"])}
                for row in db.execute("SELECT * FROM tool_resources ORDER BY id")
            ]

    def run(self, run_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise ArogoError("run_not_found", "Run does not exist; check the run ID.", 404)
            usage = db.execute(
                "SELECT * FROM provider_calls WHERE run_id=? ORDER BY id", (run_id,)
            ).fetchall()
            tools = db.execute(
                "SELECT * FROM tool_receipts WHERE run_id=? ORDER BY id", (run_id,)
            ).fetchall()
            found = self.evidence(db, {run_id: tools})[run_id]
        return {
            **dict(row),
            "skills": json.loads(row["skills"] or "[]"),
            "selection": json.loads(row["selection"] or "null"),
            "provider_calls": [{**dict(r), "cost_usd": usd(r["cost_nanos"])} for r in usage],
            "tool_receipts": [dict(r) for r in tools],
            "evidence": found,
            "cloud_attempts": self.attempts(run_id),
        }

    def run_messages(self, run_id: str) -> list[Message]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT payload FROM messages WHERE run_id=? ORDER BY id", (run_id,)
            ).fetchall()
        return [Message.model_validate_json(row["payload"]) for row in rows]

    def requests(self, agent_id: str) -> list[tuple[str, str]]:
        """Run IDs and requests of the agent's latest 200 runs."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT run_id, payload FROM messages WHERE id IN (SELECT min(id) FROM messages "
                "WHERE agent_id=? GROUP BY run_id ORDER BY 1 DESC LIMIT 200)",
                (agent_id,),
            ).fetchall()
        return [(r["run_id"], Message.model_validate_json(r["payload"]).content) for r in rows]

    def workspaces_used(self, run_ids: list[str]) -> dict[str, set[str]]:
        """The workspaces each run's own calls used, by name and by approved folder."""
        used = {run_id: set() for run_id in run_ids}
        with self.connect() as db:
            for receipt in db.execute(
                "SELECT run_id, call_id, arguments, resources FROM tool_receipts "
                f"WHERE status='succeeded' AND run_id IN ({','.join('?' * len(run_ids))})",
                run_ids,
            ):
                name = decoded(receipt, "arguments").get("workspace")
                if name and not receipt["call_id"].startswith(VERIFY):
                    used[receipt["run_id"]] |= {name, folder(receipt)}
        return used

    def isolated(self, run_id: str) -> bool:
        """A lesson, handoff or review: approved for one provider and one run only."""
        with self.connect() as db:
            return db.execute(
                "SELECT COALESCE(learned_from, handoff_id, reviews_handoff) IS NOT NULL "
                "FROM runs WHERE id=?",
                (run_id,),
            ).fetchone()[0]

    def handoff_runs(self, handoff_ids: list[str]) -> dict[str, dict]:
        """The run that carried out each handoff, with its evidence, tokens and last reply."""
        with self.connect() as db:
            runs = db.execute(
                f"SELECT * FROM runs WHERE handoff_id IN ({','.join('?' * len(handoff_ids))})",
                handoff_ids,
            ).fetchall()
            run_ids = [run["id"] for run in runs]
            marks = ",".join("?" * len(run_ids))
            by_run = {run_id: [] for run_id in run_ids}
            for receipt in db.execute(
                f"SELECT * FROM tool_receipts WHERE run_id IN ({marks}) ORDER BY id", run_ids
            ):
                by_run[receipt["run_id"]].append(receipt)
            evidences = self.evidence(db, by_run)
            tokens = db.execute(
                "SELECT run_id, sum(input_tokens + output_tokens) AS tokens FROM provider_calls "
                f"WHERE run_id IN ({marks}) GROUP BY run_id",
                run_ids,
            ).fetchall()
            unknown = db.execute(
                "SELECT run_id, count(*) AS requests FROM cloud_attempts "
                f"WHERE run_id IN ({marks}) AND status='uncertain' GROUP BY run_id",
                run_ids,
            ).fetchall()
            # With max(), SQLite takes the other columns from that same newest row.
            replies = db.execute(
                f"SELECT run_id, payload, max(id) FROM messages WHERE run_id IN ({marks}) "
                "AND json_extract(payload, '$.role')='assistant' GROUP BY run_id",
                run_ids,
            ).fetchall()
        used = {row["run_id"]: row["tokens"] for row in tokens}
        unreported = {row["run_id"]: row["requests"] for row in unknown}
        said = {r["run_id"]: Message.model_validate_json(r["payload"]).content for r in replies}
        return {
            run["handoff_id"]: dict(run)
            | {
                "evidence": evidences[run["id"]],
                "uncertain": any(r["status"] == "uncertain" for r in by_run[run["id"]]),
                "tokens": used.get(run["id"], 0),
                "unknown_usage": unreported.get(run["id"], 0),
                "reply": said.get(run["id"], ""),
            }
            for run in runs
        }

    def evidence(self, db, by_run: dict[str, list]) -> dict[str, dict]:
        """The evidence of each run from its receipts, with the task it was given and the
        attempts it revises. Every reader of a run's result uses this one answer."""
        found = {}
        for run_id, receipts in by_run.items():
            handoff = db.execute(
                "SELECT h.workspace, h.approved FROM runs r JOIN handoffs h ON h.id=r.handoff_id "
                "WHERE r.id=?",
                (run_id,),
            ).fetchone()
            earlier, task = (), None
            if handoff:
                earlier = self.earlier_receipts(db, run_id)
                if name := handoff["workspace"]:
                    approved = json.loads(handoff["approved"])["workspaces"]
                    task = approved.get(name, {}).get("digest", name)
            found[run_id] = evidence(receipts, earlier, task)
        return found

    @staticmethod
    def earlier_receipts(db, run_id: str) -> list:
        """Receipts of the handoff attempts this run revises."""
        return db.execute(
            """WITH RECURSIVE attempt(id) AS (
                   VALUES (?) UNION
                   SELECT earlier.id FROM attempt JOIN runs r ON r.id=attempt.id
                   JOIN handoffs h ON h.id=r.handoff_id
                   JOIN runs review ON review.id=h.source_run
                   JOIN runs earlier ON earlier.handoff_id=review.reviews_handoff)
               SELECT * FROM tool_receipts WHERE run_id<>? AND run_id IN attempt
               ORDER BY id""",
            (run_id, run_id),
        ).fetchall()

    def skill_sources(self) -> dict[str, dict]:
        """Which finished run each learned skill revision came from, from lesson receipts."""
        with self.connect() as db:
            rows = db.execute(
                """SELECT t.result, s.id AS run_id, s.agent_id FROM tool_receipts t
                   JOIN runs l ON l.id=t.run_id JOIN runs s ON s.id=l.learned_from
                   WHERE t.tool='propose_skill' AND t.status='succeeded' ORDER BY t.id"""
            ).fetchall()
        return {
            json.loads(r["result"])["ref"]: {"run_id": r["run_id"], "agent_id": r["agent_id"]}
            for r in rows
        }

    def skill_results(self) -> dict[str, dict]:
        """Per skill revision, among the latest 200 runs that loaded any: how many loaded it,
        ended with a check whose result speaks for all of its work, and passed it. Counts,
        not proof of cause."""
        with self.connect() as db:
            runs = db.execute(
                "SELECT id, skills FROM runs WHERE skills IS NOT NULL ORDER BY rowid DESC LIMIT 200"
            ).fetchall()
            receipts = db.execute(
                "SELECT * FROM tool_receipts WHERE run_id IN "
                f"({','.join('?' * len(runs))}) ORDER BY id",
                [r["id"] for r in runs],
            ).fetchall()
            by_run = {run["id"]: [] for run in runs}
            for receipt in receipts:
                by_run[receipt["run_id"]].append(receipt)
            evidences = self.evidence(db, by_run)
        results = {}
        for run in runs:
            check = evidences[run["id"]]["verification"]
            for ref in json.loads(run["skills"]):
                counts = results.setdefault(ref, {"loaded": 0, "checked": 0, "passed": 0})
                counts["loaded"] += 1
                if check and check["conclusive"]:
                    counts["checked"] += 1
                    counts["passed"] += check["passed"]
        return results

    def attempts(self, run_id: str) -> list[dict]:
        with self.connect() as db:
            return [
                dict(r)
                | {
                    "reserved_usd": usd(r["reserved_nanos"]),
                    "actual_usd": usd(r["actual_nanos"]) if r["actual_nanos"] is not None else None,
                    "price": json.loads(r["price"]),
                }
                for r in db.execute(
                    "SELECT id, provider, model, status, input_bound, output_bound, "
                    "reserved_nanos, actual_nanos, request_id, price FROM cloud_attempts "
                    "WHERE run_id=? ORDER BY step",
                    (run_id,),
                )
            ]

    def recover(self) -> None:
        """Called once at startup by the sole application process; never replay tools."""
        with self.connect() as db:
            db.execute("UPDATE cloud_attempts SET status='released' WHERE status='reserved'")
            db.execute("UPDATE cloud_attempts SET status='uncertain' WHERE status='sent'")
            db.execute(
                """UPDATE tool_receipts SET
                   status=CASE WHEN effects='none' THEN 'interrupted' ELSE 'uncertain' END,
                   result='Execution interrupted; inspect before retrying.'
                   WHERE status='running'"""
            )
            db.execute("UPDATE executions SET status='uncertain' WHERE status='running'")
            db.execute(
                """UPDATE runs SET status='failed', error_code='interrupted',
                   error_message='Application stopped during execution; inspect before retrying.',
                   finished_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE status='running'"""
            )

    def propose(self, config: AgentConfig, created_by: str) -> dict:
        encoded = config.model_dump_json()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM agent_proposals WHERE agent_id=?", (config.id,)
            ).fetchone()
            if existing is not None:
                if existing["config"] != encoded or existing["status"] == "rejected":
                    raise ArogoError(
                        "proposal_conflict", "Agent ID already has a different proposal.", 409
                    )
                return dict(existing)
            if db.execute("SELECT 1 FROM agents WHERE id=?", (config.id,)).fetchone():
                raise ArogoError("agent_exists", "Agent ID already exists; choose another ID.", 409)
            proposal_id = str(uuid4())
            db.execute(
                "INSERT INTO agent_proposals(id, agent_id, config, created_by) VALUES (?, ?, ?, ?)",
                (proposal_id, config.id, encoded, created_by),
            )
            return dict(
                db.execute("SELECT * FROM agent_proposals WHERE id=?", (proposal_id,)).fetchone()
            )

    def proposal(self, proposal_id: str) -> dict:
        with self.connect() as db:
            row = db.execute("SELECT * FROM agent_proposals WHERE id=?", (proposal_id,)).fetchone()
        if row is None:
            raise ArogoError("proposal_not_found", "Proposal does not exist; check its ID.", 404)
        return dict(row)

    def proposals(self) -> list[dict]:
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM agent_proposals ORDER BY rowid DESC LIMIT 100"
                ).fetchall()
            ]

    def decide_proposal(self, proposal_id: str, approve: bool, validate=None) -> dict:
        """Exact immutable proposal and registry insert commit together, once."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM agent_proposals WHERE id=?", (proposal_id,)).fetchone()
            if row is None:
                raise ArogoError(
                    "proposal_not_found", "Proposal does not exist; check its ID.", 404
                )
            target = "approved" if approve else "rejected"
            if row["status"] == target:
                return dict(row)
            if row["status"] != "pending":
                raise ArogoError(
                    "proposal_decided", "Proposal already has a different decision.", 409
                )
            if approve:
                config = AgentConfig.model_validate_json(row["config"])
                if validate:
                    validate(config)
                try:
                    db.execute(
                        "INSERT INTO agents(id, config) VALUES (?, ?)",
                        (config.id, config.model_dump_json()),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ArogoError(
                        "agent_exists", "Agent ID already exists; no profile changed.", 409
                    ) from exc
            db.execute(
                """UPDATE agent_proposals SET status=?,
                   decided_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id=?""",
                (target, proposal_id),
            )
            return dict(
                db.execute("SELECT * FROM agent_proposals WHERE id=?", (proposal_id,)).fetchone()
            )

    def record_run_skills(self, run_id: str, refs: list[str]) -> None:
        with self.connect() as db:
            db.execute("UPDATE runs SET skills=? WHERE id=?", (json.dumps(refs), run_id))

    def propose_skill(self, draft: SkillDraft, created_by: str) -> dict:
        """Identical content returns its existing revision; changed content is a new revision."""
        text, digest = encode(draft)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM skill_revisions WHERE skill_id=? AND digest=?", (draft.id, digest)
            ).fetchone()
            if existing is not None:
                return dict(existing)
            revision = db.execute(
                "SELECT COALESCE(MAX(revision), 0) + 1 FROM skill_revisions WHERE skill_id=?",
                (draft.id,),
            ).fetchone()[0]
            db.execute(
                "INSERT INTO skill_revisions(skill_id, revision, draft, digest, created_by) "
                "VALUES (?, ?, ?, ?, ?)",
                (draft.id, revision, text, digest, created_by),
            )
            return self.skill_revision(draft.id, revision, db)

    def skill_revision(self, skill_id: str, revision: int, db=None) -> dict:
        if db is None:
            with self.connect() as db:
                return self.skill_revision(skill_id, revision, db)
        row = db.execute(
            "SELECT * FROM skill_revisions WHERE skill_id=? AND revision=?", (skill_id, revision)
        ).fetchone()
        if row is None:
            raise ArogoError("skill_not_found", "Skill revision does not exist.", 404)
        if encode(SkillDraft.model_validate_json(row["draft"]))[1] != row["digest"]:
            raise ArogoError("skill_integrity", "Stored skill content changed; disabled.", 500)
        return dict(row)

    def approved_skill(self, skill_id: str, revision: int) -> SkillDraft:
        row = self.skill_revision(skill_id, revision)
        if row["status"] != "approved":
            raise ArogoError("skill_unavailable", "Assign only operator-approved skills.")
        return SkillDraft.model_validate_json(row["draft"])

    def skill_revisions(self) -> list[dict]:
        """The newest 200, rejected ones last so that they never crowd out the others."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM skill_revisions ORDER BY status='rejected', "
                "created_at DESC, skill_id, revision DESC LIMIT 200"
            ).fetchall()
        return [dict(row) for row in rows]

    def decide_skill(self, skill_id: str, revision: int, approve: bool, digest: str) -> dict:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.skill_revision(skill_id, revision, db)
            if row["digest"] != digest:
                raise ArogoError(
                    "skill_changed", "Skill content differs from what was reviewed.", 409
                )
            target = "approved" if approve else "rejected"
            if row["status"] == target:
                return row
            if row["status"] != "pending":
                raise ArogoError("skill_decided", "Skill already has a different decision.", 409)
            db.execute(
                """UPDATE skill_revisions SET status=?,
                   decided_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                   WHERE skill_id=? AND revision=?""",
                (target, skill_id, revision),
            )
            return self.skill_revision(skill_id, revision, db)

    def propose_assignment(
        self, agent_id: str, skill_id: str, revision: int, created_by: str
    ) -> dict:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            agent = db.execute("SELECT config FROM agents WHERE id=?", (agent_id,)).fetchone()
            if agent is None:
                raise ArogoError("agent_not_found", "Agent does not exist; check the catalog.", 404)
            if self.skill_revision(skill_id, revision, db)["status"] == "rejected":
                raise ArogoError("skill_unavailable", "Rejected skills cannot be assigned.")
            if f"{skill_id}@{revision}" in AgentConfig.model_validate_json(agent["config"]).skills:
                raise ArogoError(
                    "skill_assigned",
                    "Agent already has this skill revision.",
                    409,
                    no_effect=True,
                    recoverable=True,
                )
            existing = db.execute(
                "SELECT * FROM skill_assignments WHERE agent_id=? AND skill_id=? AND revision=? "
                "AND status='pending'",
                (agent_id, skill_id, revision),
            ).fetchone()
            if existing is not None:
                return dict(existing)
            assignment_id = str(uuid4())
            db.execute(
                "INSERT INTO skill_assignments(id, agent_id, skill_id, revision, created_by) "
                "VALUES (?, ?, ?, ?, ?)",
                (assignment_id, agent_id, skill_id, revision, created_by),
            )
            return self.assignment(assignment_id, db)

    def assignment(self, assignment_id: str, db=None) -> dict:
        if db is None:
            with self.connect() as db:
                return self.assignment(assignment_id, db)
        row = db.execute("SELECT * FROM skill_assignments WHERE id=?", (assignment_id,)).fetchone()
        if row is None:
            raise ArogoError("assignment_not_found", "Skill assignment does not exist.", 404)
        return dict(row)

    def assignments(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM skill_assignments ORDER BY rowid DESC LIMIT 200"
            ).fetchall()
        return [dict(row) for row in rows]

    def decide_assignment(self, assignment_id: str, approve: bool) -> dict:
        """Pins the approved revision in the agent profile; tools and limits never change."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.assignment(assignment_id, db)
            target = "approved" if approve else "rejected"
            if row["status"] == target:
                return row
            if row["status"] != "pending":
                raise ArogoError(
                    "assignment_decided", "Assignment already has a different decision.", 409
                )
            if approve:
                skill = self.skill_revision(row["skill_id"], row["revision"], db)
                if skill["status"] != "approved":
                    raise ArogoError(
                        "skill_unapproved", "Approve the skill revision before assigning it.", 409
                    )
                config = AgentConfig.model_validate_json(
                    db.execute(
                        "SELECT config FROM agents WHERE id=?", (row["agent_id"],)
                    ).fetchone()["config"]
                )
                refs = tuple(s for s in config.skills if split_ref(s)[0] != row["skill_id"])
                config = AgentConfig.model_validate_json(
                    config.model_copy(
                        update={"skills": (*refs, f"{row['skill_id']}@{row['revision']}")}
                    ).model_dump_json()
                )
                db.execute(
                    "UPDATE agents SET config=? WHERE id=?", (config.model_dump_json(), config.id)
                )
            db.execute(
                """UPDATE skill_assignments SET status=?,
                   decided_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id=?""",
                (target, assignment_id),
            )
            return self.assignment(assignment_id, db)

    def add_skill(self, agent_id: str, skill_id: str, revision: int) -> AgentConfig:
        """Operator assignment of an approved revision, replacing any other revision of
        the same skill. Like removal it is the operator's own act, so no proposal row."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT config FROM agents WHERE id=?", (agent_id,)).fetchone()
            if row is None:
                raise ArogoError("agent_not_found", "Agent does not exist; check GET /agents.", 404)
            if self.skill_revision(skill_id, revision, db)["status"] != "approved":
                raise ArogoError("skill_unavailable", "Assign only operator-approved skills.")
            config = AgentConfig.model_validate_json(row["config"])
            ref = f"{skill_id}@{revision}"
            if ref in config.skills:
                raise ArogoError("skill_assigned", "Agent already has this skill revision.", 409)
            refs = tuple(s for s in config.skills if split_ref(s)[0] != skill_id)
            config = AgentConfig.model_validate_json(
                config.model_copy(update={"skills": (*refs, ref)}).model_dump_json()
            )
            db.execute(
                "UPDATE agents SET config=? WHERE id=?", (config.model_dump_json(), agent_id)
            )
            return config

    def remove_skill(self, agent_id: str, skill_id: str) -> AgentConfig:
        """Operator removal only narrows a profile; the stored revision is retained."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT config FROM agents WHERE id=?", (agent_id,)).fetchone()
            if row is None:
                raise ArogoError("agent_not_found", "Agent does not exist; check GET /agents.", 404)
            config = AgentConfig.model_validate_json(row["config"])
            refs = tuple(s for s in config.skills if split_ref(s)[0] != skill_id)
            if refs == config.skills:
                raise ArogoError("skill_not_assigned", "Agent does not have this skill.", 404)
            config = config.model_copy(update={"skills": refs})
            db.execute(
                "UPDATE agents SET config=? WHERE id=?", (config.model_dump_json(), agent_id)
            )
            return config

    def upgrade_agent(
        self, expected: AgentConfig, config: AgentConfig, *, idle: bool = False
    ) -> None:
        """Compare-and-swap for profile changes; never overwrites other edits. With `idle`,
        refused while the agent has a run in progress, so a run never changes mid-way."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT config FROM agents WHERE id=?", (expected.id,)).fetchone()
            # Compare parsed profiles: older rows lack fields that later versions add by default.
            if row is None or AgentConfig.model_validate_json(row["config"]) != expected:
                raise ArogoError(
                    "profile_changed", "Agent profile changed; upgrade not applied.", 409
                )
            if (
                idle
                and db.execute(
                    "SELECT 1 FROM runs WHERE agent_id=? AND status='running'", (expected.id,)
                ).fetchone()
            ):
                raise ArogoError(
                    "agent_busy", "Stop the active reply before changing settings.", 409
                )
            db.execute(
                "UPDATE agents SET config=? WHERE id=?", (config.model_dump_json(), expected.id)
            )

    def new_conversation(self, agent_id: str) -> int:
        """Operator action: later model context starts after the agent's latest message.

        History and audit records are unchanged. Refused while a run is active, so a run
        never sees its context move underneath it.
        """
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM agents WHERE id=?", (agent_id,)).fetchone() is None:
                raise ArogoError("agent_not_found", "Agent does not exist; check GET /agents.", 404)
            if db.execute(
                "SELECT 1 FROM runs WHERE agent_id=? AND status='running'", (agent_id,)
            ).fetchone():
                raise ArogoError(
                    "agent_busy", "Agent has an active run; wait or stop it first.", 409
                )
            boundary = db.execute(
                "SELECT COALESCE(MAX(id), 0) FROM messages WHERE agent_id=?", (agent_id,)
            ).fetchone()[0]
            db.execute(
                "INSERT INTO context_starts(agent_id, after_message_id) VALUES (?, ?) "
                "ON CONFLICT(agent_id) DO UPDATE SET after_message_id=excluded.after_message_id, "
                "created_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now')",
                (agent_id, boundary),
            )
            return boundary

    def context_starts(self) -> dict[str, int]:
        with self.connect() as db:
            rows = db.execute("SELECT agent_id, after_message_id FROM context_starts").fetchall()
        return {row["agent_id"]: row["after_message_id"] for row in rows}
