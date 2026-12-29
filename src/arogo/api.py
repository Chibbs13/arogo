import asyncio
import os
import sqlite3
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import asdict
from importlib.resources import files
from pathlib import Path
from typing import Annotated

import httpx2 as httpx
from fastapi import FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import backup, credentials, folders, workspace_view
from .architect import (
    DELEGATION,
    LEGACY_MASTER_TOOLS,
    MANAGEMENT_TOOLS,
    NO_DELEGATION,
    PREVIOUS_MASTER_TOOLS,
    SOLO_MASTER_TOOLS,
    UNTAUGHT_MASTER_TOOLS,
    Approval,
    Architect,
    LearnRequest,
    SkillApproval,
    master_config,
    on_local_model,
    public_proposal,
    public_skill,
)
from .auth import COOKIE, Login, OperatorAuth
from .claude_cli import ClaudeCli
from .cloud import CloudProvider, configured_models, reviewed_models
from .codex_cli import CodexCli
from .engine import Engine
from .errors import ArogoError, provider_not_chosen
from .execution import ExecutionBackend
from .handoffs import ChangeRequest, HandoffDecision
from .instance import default_database, single_instance
from .local_setup import DownloadApproval, LocalChoice, LocalSetup
from .mcp_tools import MCPIntegration, ServerApproval
from .models import (
    NOT_CHOSEN,
    AgentConfig,
    ApiKey,
    BudgetApproval,
    CloudApproval,
    ModelPreference,
    ProfileUpdate,
    SendMessage,
    SignInCode,
    Skill,
    SkillChoice,
    SubscriptionApproval,
    VoicePreference,
)
from .ollama import LocalModels, local_url
from .providers import DeterministicProvider, Provider
from .resources import WorkspaceApproval, approve_workspace, revoke_resource
from .runs import RunManager
from .speech import MAX_AUDIO_BYTES, OfflineSpeech
from .store import Store
from .subscription_cli import SubscriptionCli
from .tool_proposals import GrantDecision, GrantRequest
from .tools import ToolRegistry, default_registry
from .web_tools import HttpApproval, WebRetrieval, approve_http


def local_model_settings() -> dict:
    """Operator restrictions: AROGO_OLLAMA_MODELS allow-list, AROGO_MODEL_TIERS
    (model=simple|moderate|complex, comma-separated) and AROGO_MODEL_MEMORY_GB."""
    allowed = tuple(
        m.strip() for m in os.environ.get("AROGO_OLLAMA_MODELS", "").split(",") if m.strip()
    )
    tiers = {}
    for item in os.environ.get("AROGO_MODEL_TIERS", "").split(","):
        if item.strip():
            name, _, tier = item.strip().rpartition("=")
            if not name or tier not in {"simple", "moderate", "complex"}:
                raise ArogoError("model_configuration", "AROGO_MODEL_TIERS uses model=tier pairs.")
            tiers[name] = tier
    memory = os.environ.get("AROGO_MODEL_MEMORY_GB")
    try:
        limit = int(float(memory) * 1024**3) if memory else None
    except ValueError as exc:
        raise ArogoError("model_configuration", "AROGO_MODEL_MEMORY_GB must be a number.") from exc
    return {"allowed": allowed, "tiers": tiers, "memory_limit": limit}


SUBSCRIPTIONS = {"claude": ClaudeCli, "codex": CodexCli}
CLOUD_KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}


def subscriptions() -> set[str]:
    """Subscription programs offered: ChatGPT unless the host says otherwise. Claude needs the
    host's own choice, because it may not be offered to other users (docs/provider-plan.md)."""
    chosen = {x.strip() for x in os.environ.get("AROGO_SUBSCRIPTIONS", "codex").split(",")} - {""}
    if chosen - set(SUBSCRIPTIONS):
        raise ArogoError(
            "subscription_configuration", "AROGO_SUBSCRIPTIONS accepts: claude, codex."
        )
    return chosen


def create_app(
    db_path: Path | None = None,
    *,
    providers: dict[str, Provider] | None = None,
    tools: ToolRegistry | None = None,
    demo: AgentConfig | None = None,
    master: AgentConfig | None = None,
    skills: dict[str, Skill] | None = None,
    ui_path: Path | None = None,
    speech: OfflineSpeech | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        path = db_path or default_database()
        async with AsyncExitStack() as resources:
            resources.enter_context(single_instance(path))
            existed = path.exists()
            store = Store(path)
            if existed:
                backup.daily(path)
            app.state.auth = OperatorAuth()
            if app.state.auth.generated:
                print(f"Local operator code: {app.state.auth.token}", flush=True)
            store.recover()
            store.seed(
                demo
                or AgentConfig.model_validate_json(files("arogo").joinpath("demo.json").read_text())
            )
            enabled = (
                dict(providers)
                if providers is not None
                else {"deterministic": DeterministicProvider()}
            )
            configured_master = master
            app.state.cloud_error = None

            async def enable_cloud(provider_id: str, key: str, offers: list) -> None:
                headers = {"Authorization": f"Bearer {key}"}
                if provider_id == "anthropic" and os.environ.get("ANTHROPIC_WORKSPACE_ID"):
                    headers["anthropic-workspace-id"] = os.environ["ANTHROPIC_WORKSPACE_ID"]
                cloud_client = await resources.enter_async_context(
                    httpx.AsyncClient(
                        headers=headers,
                        timeout=120.0,
                        trust_env=False,
                        follow_redirects=False,
                    )
                )
                enabled[provider_id] = CloudProvider(provider_id, offers, cloud_client)

            async def use_saved_key(provider_id: str) -> bool:
                """Offer the reviewed models with the key the operator saved in Arogo."""
                key = await run_in_threadpool(credentials.read, provider_id)
                if key:
                    offers = [m for m in reviewed_models() if m.provider == provider_id]
                    await enable_cloud(provider_id, key, offers)
                return bool(key)

            app.state.use_saved_key = use_saved_key
            app.state.host_cloud = set()  # Set up outside Arogo, so not changed inside it.
            if providers is None:
                try:
                    cloud_models = configured_models()
                    for provider_id, variable in CLOUD_KEYS.items():
                        offers = [m for m in cloud_models if m.provider == provider_id]
                        if not offers:
                            continue
                        app.state.host_cloud.add(provider_id)
                        key = os.environ.get(variable)
                        if not key:
                            app.state.cloud_error = {
                                "code": "cloud_credentials",
                                "message": f"Configured {provider_id} requires its API key; "
                                "local chat remains available.",
                            }
                            continue
                        await enable_cloud(provider_id, key, offers)
                except ArogoError as exc:
                    app.state.cloud_error = {"code": exc.code, "message": exc.message}
                if credentials.available():
                    for provider_id in CLOUD_KEYS.keys() - app.state.host_cloud:
                        try:
                            await use_saved_key(provider_id)
                        except ArogoError as exc:
                            app.state.cloud_error = {"code": exc.code, "message": exc.message}
            if providers is None:
                enabled |= {name: SUBSCRIPTIONS[name]() for name in subscriptions()}
            for provider in enabled.values():
                if isinstance(provider, SubscriptionCli):
                    resources.push_async_callback(provider.close)
            waiting_provider = None
            app.state.provider_error = None
            selected = os.environ.get("AROGO_OLLAMA_MODEL") if providers is None else None
            if providers is None and master is None and not selected:
                # No model was named: keep the one Arogo already uses, or open without any.
                people = store.agents()
                known = {agent.id: agent for agent in people}.get("arogo")
                if known is not None and known.provider == "ollama":
                    selected = known.model
                elif known is None or known.provider == NOT_CHOSEN:
                    configured_master = master_config(NOT_CHOSEN, NOT_CHOSEN)
                    # Another agent may still use a local model.
                    selected = next((a.model for a in people if a.provider == "ollama"), None)
            client = await resources.enter_async_context(
                httpx.AsyncClient(
                    base_url=local_url(
                        os.environ.get("AROGO_OLLAMA_URL", "http://127.0.0.1:11434")
                    ),
                    trust_env=False,
                    follow_redirects=False,
                    timeout=120.0,
                )
            )
            app.state.local_setup = LocalSetup(client)
            resources.push_async_callback(app.state.local_setup.cancel)
            if selected:
                provider = LocalModels(client, selected, **local_model_settings())
                try:
                    await provider.verify()
                    enabled["ollama"] = provider
                except ArogoError as exc:
                    if exc.code not in {
                        "provider_unavailable",
                        "provider_timeout",
                        "model_not_installed",
                    }:
                        raise
                    waiting_provider = provider
                    app.state.provider_error = {"code": exc.code, "message": exc.message}
                if configured_master is None or configured_master.provider != NOT_CHOSEN:
                    configured_master = master_config("ollama", selected)
            engine = Engine(
                store,
                enabled,
                tools if tools is not None else default_registry(),
                skills,
            )
            execution = ExecutionBackend(store)
            engine.tools.tools.update({tool.name: tool for tool in execution.tools()})
            app.state.execution = execution
            # Verified in the background so startup never waits on WSL; until it passes,
            # execution_run reports unavailable and cannot be assigned or run.
            app.state.isolation_check = asyncio.create_task(execution.startup_check())
            web = WebRetrieval()
            engine.tools.tools.update({tool.name: tool for tool in web.tools()})
            integration = MCPIntegration(store)
            engine.tools.tools.update({tool.name: tool for tool in integration.tools()})
            app.state.mcp = integration
            architect = Architect(engine)
            engine.tools = architect.registry()
            engine.tools.carry_forward_grants(store)
            if configured_master is not None:
                if configured_master.id != "arogo":
                    raise ArogoError("master_identity", "Master must have the stable ID arogo.")
                if waiting_provider is None and configured_master.provider != NOT_CHOSEN:
                    engine.validate_agent(configured_master)
                store.seed(configured_master)
                saved = store.agent("arogo")
                first_choice = saved.provider == NOT_CHOSEN != configured_master.provider
                if first_choice or (
                    waiting_provider is None
                    and saved.provider == configured_master.provider == "ollama"
                    and saved.model != configured_master.model
                ):
                    # The operator selected a first model, or another verified local one. Only
                    # the model changes, here and where the instructions name it for new agents.
                    adopted = on_local_model(
                        saved, configured_master.provider, configured_master.model
                    )
                    store.upgrade_agent(saved, adopted)
                    saved = adopted
                if (saved.provider, saved.model) != (
                    configured_master.provider,
                    configured_master.model,
                ):
                    raise ArogoError(
                        "master_model_mismatch",
                        "Model differs from the persistent master. Start Ollama with the selected "
                        "model installed, or use the original model.",
                    )
                if (
                    saved.allowed_tools in (LEGACY_MASTER_TOOLS, PREVIOUS_MASTER_TOOLS)
                    and saved.allowed_tools != configured_master.allowed_tools
                ):
                    # One-time host upgrade: add propose-only skill tools and their guidance.
                    store.upgrade_agent(
                        saved,
                        saved.model_copy(
                            update={
                                "allowed_tools": configured_master.allowed_tools,
                                "instructions": configured_master.instructions,
                            }
                        ),
                    )
                elif (
                    saved.allowed_tools in (UNTAUGHT_MASTER_TOOLS, SOLO_MASTER_TOOLS)
                    and saved.allowed_tools != configured_master.allowed_tools
                ):
                    # Lessons and handoffs each added one tool. The operator may have edited the
                    # instructions, so only the exact sentence that ruled out delegation changes.
                    store.upgrade_agent(
                        saved,
                        saved.model_copy(
                            update={
                                "allowed_tools": configured_master.allowed_tools,
                                "instructions": saved.instructions.replace(
                                    NO_DELEGATION, DELEGATION
                                ),
                            }
                        ),
                    )
            app.state.engine = engine
            app.state.architect = architect
            app.state.waiting_provider = waiting_provider
            app.state.runs = RunManager(engine)
            speech_path = os.environ.get("AROGO_VOSK_MODEL")
            app.state.speech = speech or OfflineSpeech(Path(speech_path) if speech_path else None)
            try:
                yield
            finally:
                app.state.isolation_check.cancel()
                with suppress(asyncio.CancelledError):
                    await app.state.isolation_check
                await app.state.runs.close()

    app = FastAPI(title="Arogo", version="0.1.0", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])

    @app.middleware("http")
    async def check_origin(request: Request, call_next):
        # Previews are fetched by an opaque-origin frame (no cookie, Origin: null). They
        # are read-only GETs authorized by their own signed path, checked by the route.
        if request.method in {"GET", "HEAD"} and request.url.path.startswith("/preview/"):
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "code": "origin_denied",
                        "message": "Cross-origin access is disabled.",
                    }
                },
            )
        public = request.url.path in {"/", "/health", "/session"} or request.url.path.startswith(
            "/assets/"
        )
        if not public:
            try:
                request.app.state.auth.authorize(request)
            except ArogoError as exc:
                return JSONResponse(
                    status_code=exc.status,
                    content={"error": {"code": exc.code, "message": exc.message}},
                )
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "code": "origin_denied",
                        "message": "Cross-site requests are disabled.",
                    }
                },
            )
        response = await call_next(request)
        if not request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/session")
    async def session(request: Request):
        auth = request.app.state.auth
        return {
            "authenticated": auth.authenticated(request),
            "csrf": auth.csrf if auth.browser(request) else None,
        }

    @app.post("/session")
    async def login(value: Login, request: Request):
        auth = request.app.state.auth
        auth.login(value.token)
        response = JSONResponse({"authenticated": True, "csrf": auth.csrf})
        response.set_cookie(
            COOKIE, auth.session, max_age=43200, httponly=True, samesite="strict", path="/"
        )
        return response

    @app.delete("/session")
    async def logout(request: Request):
        request.app.state.auth.authorize(request)
        request.app.state.auth.expires = 0
        request.app.state.auth.preview_key = os.urandom(32)
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(COOKIE, path="/")
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # Never repeat what was sent: it can be an API key or a sign-in code.
        kept = [{k: e[k] for k in ("type", "loc", "msg")} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": jsonable_encoder(kept)})

    @app.exception_handler(ArogoError)
    async def expected_error(request: Request, exc: ArogoError):
        return JSONResponse(
            status_code=exc.status,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "run_id": exc.run_id,
                }
            },
        )

    @app.exception_handler(sqlite3.Error)
    async def database_error(request: Request, exc: sqlite3.Error):
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "storage_unavailable",
                    "message": "Database unavailable; check disk and file access.",
                }
            },
        )

    @app.get("/health")
    async def health(request: Request):
        if not request.app.state.auth.authenticated(request):
            return {"status": "locked"}
        engine = request.app.state.engine
        enabled = engine.providers
        problem = request.app.state.provider_error
        master = {agent.id: agent for agent in engine.store.agents()}.get("arogo")
        if master is not None and master.provider == NOT_CHOSEN:
            problem = None  # A local model's state is not Arogo's concern here.
            if engine.store.model_preference("arogo").provider is None:
                missing = provider_not_chosen()
                problem = {"code": missing.code, "message": missing.message}
        return {
            "status": "ok",
            "providers": list(enabled),
            "live_inference": any(p.capabilities.inference for p in enabled.values()),
            "provider_error": problem,
            "cloud_error": request.app.state.cloud_error,
        }

    @app.get("/models")
    async def models(request: Request):
        engine = request.app.state.engine
        stats = engine.store.model_stats()
        listed = []
        for key, provider in engine.providers.items():
            for profile in provider.profiles(key):
                entry = asdict(profile)
                entry["observed"] = stats.get(f"{key}/{profile.model}")
                listed.append(entry)
        local = engine.providers.get("ollama")
        return {
            "models": listed,
            "memory_budget_bytes": getattr(local, "memory_budget", None),
            "memory_budget_source": getattr(local, "memory_source", None),
            "preferences": engine.store.model_preferences(),
        }

    @app.get("/tools")
    async def tool_catalog(request: Request):
        registry = request.app.state.engine.tools
        return {
            "tools": [
                tool.manifest()
                | {
                    "digest": tool.digest(),
                    "unavailable_reason": tool.availability() if tool.availability else None,
                    "assignable": tool.name in request.app.state.architect.specialist_tools(),
                }
                for tool in registry.tools.values()
            ],
            "resources": registry.store.resources(),
        }

    @app.post("/tool-resources/workspace")
    async def add_workspace(value: WorkspaceApproval, request: Request):
        return approve_workspace(request.app.state.engine.store, value)

    @app.get("/workspaces/{resource_id}/entries")
    async def workspace_entries(resource_id: str, request: Request, path: str = "."):
        return await run_in_threadpool(
            workspace_view.entries, request.app.state.engine.store, resource_id, path
        )

    @app.get("/workspaces/{resource_id}/content")
    async def workspace_content(resource_id: str, request: Request, path: str):
        return await run_in_threadpool(
            workspace_view.content, request.app.state.engine.store, resource_id, path
        )

    @app.get("/workspaces/{resource_id}/preview")
    async def workspace_preview_url(resource_id: str, request: Request):
        resource, _ = workspace_view.workspace(request.app.state.engine.store, resource_id)
        token = workspace_view.preview_token(request.app.state.auth.preview_key, resource)
        return {"url": f"/preview/{resource_id}/{token}/"}

    @app.get("/preview/{resource_id}/{token}/{path:path}", include_in_schema=False)
    async def workspace_preview(resource_id: str, token: str, path: str, request: Request):
        data, kind, policy = await run_in_threadpool(
            workspace_view.preview,
            request.app.state.engine.store,
            request.app.state.auth.preview_key,
            resource_id,
            token,
            path,
            str(request.base_url).rstrip("/"),
        )
        return Response(data, media_type=kind, headers={"Content-Security-Policy": policy})

    @app.get("/agents/{agent_id}/executions")
    async def agent_executions(agent_id: str, request: Request):
        return workspace_view.executions(request.app.state.engine.store, agent_id)

    @app.post("/execution/verify")
    async def verify_execution(request: Request):
        return await request.app.state.execution.verify()

    @app.post("/tool-resources/http")
    async def add_http(value: HttpApproval, request: Request):
        return approve_http(request.app.state.engine.store, value)

    @app.post("/tool-resources/mcp")
    async def add_mcp(value: ServerApproval, request: Request):
        resource = await request.app.state.mcp.approve(value)
        registry = request.app.state.engine.tools
        registry.tools = {
            name: tool for name, tool in registry.tools.items() if tool.resource_kind != "mcp"
        }
        registry.tools.update({tool.name: tool for tool in request.app.state.mcp.tools()})
        return resource

    @app.get("/executions/{execution_id}")
    async def inspect_execution(execution_id: str, request: Request):
        with request.app.state.engine.store.connect() as db:
            row = db.execute("SELECT * FROM executions WHERE id=?", (execution_id,)).fetchone()
        if row is None:
            raise ArogoError("execution_missing", "Execution does not exist.", 404)
        return dict(row)

    @app.post("/executions/{execution_id}/stop")
    async def stop_execution(execution_id: str, request: Request):
        row = await inspect_execution(execution_id, request)
        with request.app.state.engine.store.connect() as db:
            active = db.execute(
                "SELECT 1 FROM runs WHERE id=? AND agent_id=? AND status='running'",
                (row["run_id"], row["agent_id"]),
            ).fetchone()
        if row["status"] != "running" or not active:
            raise ArogoError(
                "execution_not_running", "This execution is not active; refresh its status.", 409
            )
        request.app.state.runs.stop(row["agent_id"])
        return {"stopping": execution_id}

    @app.delete("/tool-resources/{resource_id}")
    async def remove_resource(resource_id: str, request: Request):
        revoke_resource(request.app.state.engine.store, resource_id)
        registry = request.app.state.engine.tools
        registry.tools = {
            name: tool for name, tool in registry.tools.items() if tool.resource_kind != "mcp"
        }
        registry.tools.update({tool.name: tool for tool in request.app.state.mcp.tools()})
        for agent in request.app.state.engine.store.agents():
            if (
                any(resource_id in grant.resources for grant in agent.tool_grants)
                and (task := request.app.state.runs.active.get(agent.id)) is not None
                and not task.done()
            ):
                request.app.state.runs.stop(agent.id)
        return {"revoked": resource_id}

    @app.get("/tool-proposals")
    async def tool_proposals(request: Request):
        return request.app.state.architect.grants.list()

    @app.post("/tool-proposals")
    async def propose_tools(value: GrantRequest, request: Request):
        return request.app.state.architect.grants.propose(value, "operator")

    @app.post("/tool-proposals/{proposal_id}/decision")
    async def decide_tools(proposal_id: str, value: GrantDecision, request: Request):
        return request.app.state.architect.grants.decide(proposal_id, value)

    @app.delete("/agents/{agent_id}/tools/{tool_name}")
    async def revoke_tool(agent_id: str, tool_name: str, request: Request):
        if tool_name in MANAGEMENT_TOOLS:
            raise ArogoError(
                "management_tool", "Management tools require a host profile review.", 403
            )
        result = request.app.state.architect.grants.revoke(agent_id, tool_name)
        if (task := request.app.state.runs.active.get(agent_id)) is not None and not task.done():
            request.app.state.runs.stop(agent_id)
        return result

    @app.get("/spending")
    async def spending(request: Request):
        return request.app.state.engine.billing.status() | {
            "configuration_error": request.app.state.cloud_error
        }

    @app.post("/spending/budget")
    async def budget(approval: BudgetApproval, request: Request):
        request.app.state.engine.billing.budget(approval)
        return await spending(request)

    @app.post("/agents/{agent_id}/cloud-authorization")
    async def authorize_cloud(agent_id: str, approval: CloudApproval, request: Request):
        request.app.state.engine.billing.authorize(agent_id, approval)
        return await spending(request)

    @app.delete("/agents/{agent_id}/cloud-authorization")
    async def revoke_cloud(agent_id: str, request: Request):
        request.app.state.engine.billing.revoke(agent_id)
        return await spending(request)

    @app.post("/agents/{agent_id}/subscription-authorization")
    async def authorize_subscription(
        agent_id: str, approval: SubscriptionApproval, request: Request
    ):
        request.app.state.engine.billing.authorize_subscription(agent_id, approval)
        return await spending(request)

    @app.get("/cloud-keys")
    async def cloud_keys(request: Request):
        """Whether a key is there, never any part of one."""
        state = request.app.state
        return {
            "storage": credentials.available(),
            "providers": {
                name: "host"
                if name in state.host_cloud
                else "saved"
                if name in state.engine.providers
                else None
                for name in CLOUD_KEYS
            },
        }

    def own_key(request: Request, provider_id: str) -> None:
        if provider_id not in CLOUD_KEYS:
            raise ArogoError("provider_unavailable", "That provider is not supported.", 404)
        if provider_id in request.app.state.host_cloud:
            raise ArogoError(
                "cloud_configuration",
                "This provider is set up outside Arogo; change it there.",
                409,
            )

    @app.post("/cloud-keys/{provider_id}")
    async def save_key(provider_id: str, value: ApiKey, request: Request):
        own_key(request, provider_id)
        await run_in_threadpool(credentials.save, provider_id, value.key.get_secret_value())
        await request.app.state.use_saved_key(provider_id)
        return await cloud_keys(request)

    @app.delete("/cloud-keys/{provider_id}")
    async def remove_key(provider_id: str, request: Request):
        own_key(request, provider_id)
        await run_in_threadpool(credentials.delete, provider_id)
        engine = request.app.state.engine
        engine.providers.pop(provider_id, None)  # The next request, even mid-reply, is refused.
        for agent_id, grant in engine.billing.status()["authorizations"].items():
            if grant["active"] and grant["provider"] == provider_id:
                engine.billing.revoke(agent_id)
        return await cloud_keys(request)

    @app.get("/local-setup")
    async def local_setup(request: Request):
        return await request.app.state.local_setup.status()

    @app.post("/local-setup/download")
    async def download_model(value: DownloadApproval, request: Request):
        request.app.state.local_setup.download(value)
        return await local_setup(request)

    @app.delete("/local-setup/download")
    async def cancel_download(request: Request):
        await request.app.state.local_setup.cancel()
        return await local_setup(request)

    @app.post("/agents/{agent_id}/local-model", response_model=AgentConfig)
    async def use_local_model(agent_id: str, value: LocalChoice, request: Request):
        """Operator action: this agent runs on this installed local model from now on."""
        state, engine = request.app.state, request.app.state.engine
        agent = engine.store.agent(agent_id)
        if agent.allowed_models and value.model not in agent.allowed_models:
            raise ArogoError(
                "model_restricted", "This agent's profile does not allow that model.", 403
            )
        local = LocalModels(state.local_setup.client, value.model, **local_model_settings())
        await local.verify()
        chosen = on_local_model(agent, "ollama", value.model)
        schemas = engine.tools.schemas(chosen)
        if schemas and not local.model_capabilities(value.model).supports_tools:
            raise ArogoError("unsupported_tools", "Choose a local model that supports tools.")
        if chosen != agent:
            engine.store.upgrade_agent(agent, chosen, idle=True)
        engine.store.save_model_preference(agent_id, ModelPreference(mode="profile"))
        engine.providers["ollama"] = local
        state.waiting_provider = state.provider_error = None
        return chosen

    @app.get("/agents/{agent_id}/folder")
    async def folder_choices(agent_id: str, request: Request):
        engine = request.app.state.engine
        assignable = request.app.state.architect.specialist_tools()
        return {
            "suggested": str(folders.suggested(engine.store.agent(agent_id))),
            "programs": all(
                tool.name in assignable
                for tool in engine.tools.tools.values()
                if folders.level(tool) == "run"
            ),
        }

    @app.post("/agents/{agent_id}/folder")
    async def share_folder(agent_id: str, value: folders.FolderApproval, request: Request):
        state = request.app.state
        return folders.share(state.engine, state.architect.grants, agent_id, value)

    @app.get("/execution/setup")
    async def execution_setup(request: Request):
        return {"state": await request.app.state.execution.diagnose()}

    def subscription(request: Request, provider_id: str) -> SubscriptionCli:
        provider = request.app.state.engine.providers.get(provider_id)
        if not isinstance(provider, SubscriptionCli):
            raise ArogoError("provider_unavailable", "That subscription is not enabled.", 404)
        return provider

    @app.get("/subscriptions/{provider_id}")
    async def subscription_status(provider_id: str, request: Request):
        return await subscription(request, provider_id).status()

    @app.post("/subscriptions/{provider_id}/connect")
    async def connect_subscription(provider_id: str, request: Request):
        return await subscription(request, provider_id).connect()

    @app.post("/subscriptions/{provider_id}/code", status_code=204)
    async def submit_code(provider_id: str, value: SignInCode, request: Request):
        await subscription(request, provider_id).submit_code(value.code)

    @app.post("/subscriptions/{provider_id}/disconnect")
    async def disconnect_subscription(provider_id: str, request: Request):
        await subscription(request, provider_id).disconnect()
        return await subscription_status(provider_id, request)

    @app.post("/models/refresh")
    async def refresh_models(request: Request):
        # Explicit operator action; discovery never runs per execution step.
        local = request.app.state.engine.providers.get("ollama")
        if not isinstance(local, LocalModels):
            raise ArogoError("provider_unavailable", "Local model discovery is not enabled.", 503)
        await local.verify()
        return await models(request)

    @app.post("/agents/{agent_id}/model", response_model=ModelPreference)
    async def save_model(agent_id: str, preference: ModelPreference, request: Request):
        engine = request.app.state.engine
        agent = engine.store.agent(agent_id)
        if preference.mode == "model":
            if (
                not preference.provider
                and agent.allowed_models
                and preference.model not in agent.allowed_models
            ):
                raise ArogoError(
                    "model_restricted", "This agent's profile does not allow that model.", 403
                )
            engine.validate_agent(agent, preference.model, preference.provider)
        engine.store.save_model_preference(agent_id, preference)
        return preference

    @app.get("/conversation-starts")
    async def conversation_starts(request: Request):
        return request.app.state.engine.store.context_starts()

    @app.post("/agents/{agent_id}/conversation/new")
    async def new_conversation(agent_id: str, request: Request):
        # Operator action only: no tool or chat text can move the context boundary.
        boundary = request.app.state.engine.store.new_conversation(agent_id)
        return {"agent_id": agent_id, "after_message_id": boundary}

    @app.get("/agents", response_model=list[AgentConfig])
    async def agents(request: Request):
        return request.app.state.engine.store.agents()

    @app.post("/agents/{agent_id}/profile", response_model=AgentConfig)
    async def update_profile(agent_id: str, update: ProfileUpdate, request: Request):
        # Operator action only. The run spending limit belongs to cloud authorization;
        # any edit here changes the profile digest, so paid use needs fresh authorization.
        store = request.app.state.engine.store
        current = store.agent(agent_id)
        cost = current.limits.max_cost_usd
        if "max_cost_usd" in update.limits.model_fields_set and update.limits.max_cost_usd != cost:
            raise ArogoError(
                "spending_disabled", "Change spending only through cloud authorization.", 403
            )
        limits = update.limits.model_copy(update={"max_cost_usd": cost})
        try:
            revised = AgentConfig.model_validate_json(
                current.model_copy(
                    update={
                        "purpose": update.purpose,
                        "personality": update.personality,
                        "instructions": update.instructions,
                        "limits": limits,
                        "verification": update.verification,
                    }
                ).model_dump_json()
            )
        except ValidationError as exc:
            raise ArogoError(
                "invalid_profile",
                "Verification needs the agent's own execution_run capability.",
                422,
            ) from exc
        if revised.verification:
            # The check uses only the agent's existing, approved execution scope. Runtime
            # availability (isolation verified this session) is checked when it runs.
            grant = next((g for g in revised.tool_grants if g.tool == "execution_run"), None)
            if grant is None or revised.verification.workspace not in grant.resources:
                raise ArogoError(
                    "resource_denied", "Verify only in a workspace this agent may execute in.", 403
                )
        store.upgrade_agent(current, revised, idle=True)
        return revised

    @app.get("/speech")
    async def speech_settings(request: Request):
        return {
            "transcription": request.app.state.speech.status(),
            "preferences": request.app.state.engine.store.voice_preferences(),
        }

    @app.post("/agents/{agent_id}/voice", response_model=VoicePreference)
    async def save_voice(agent_id: str, preference: VoicePreference, request: Request):
        return request.app.state.engine.store.save_voice(agent_id, preference)

    @app.post("/speech/transcriptions")
    async def transcribe(request: Request):
        if request.headers.get("content-type", "").split(";", 1)[0] != "audio/wav":
            raise ArogoError("audio_format", "Send audio/wav from the recording control.", 415)
        audio = bytearray()
        try:
            async with asyncio.timeout(10):
                async for chunk in request.stream():
                    if len(audio) + len(chunk) > MAX_AUDIO_BYTES:
                        raise ArogoError(
                            "audio_size", "Recording exceeds the 2 MiB audio limit.", 413
                        )
                    audio.extend(chunk)
        except TimeoutError as exc:
            raise ArogoError("audio_timeout", "Audio upload timed out. Record again.", 408) from exc
        text = await run_in_threadpool(request.app.state.speech.transcribe, bytes(audio))
        return JSONResponse({"text": text}, headers={"Cache-Control": "no-store"})

    async def connect_local(agent_id: str, request: Request):
        """Use the local model as soon as Ollama is reachable, without a restart."""
        waiting = request.app.state.waiting_provider
        if (
            waiting is not None
            and request.app.state.engine.store.agent(agent_id).provider == "ollama"
        ):
            try:
                await waiting.verify()
                request.app.state.engine.providers["ollama"] = waiting
                request.app.state.waiting_provider = None
                request.app.state.provider_error = None
            except ArogoError as exc:
                if exc.code not in {
                    "provider_unavailable",
                    "provider_timeout",
                    "model_not_installed",
                }:
                    raise
                request.app.state.provider_error = {"code": exc.code, "message": exc.message}

    @app.post("/agents/{agent_id}/messages")
    async def send(agent_id: str, message: SendMessage, request: Request):
        await connect_local(agent_id, request)
        # Each send runs as a task so the operator can stop it. Cancellation reaches the
        # engine as CancelledError: the run is recorded cancelled with no retry or escalation.
        return await request.app.state.runs.send(agent_id, message.content)

    @app.post("/runs/{run_id}/learn")
    async def learn(run_id: str, value: LearnRequest, request: Request):
        # Operator action only; it can at most lead to proposals the operator then decides.
        await connect_local("arogo", request)
        state = request.app.state
        return await state.architect.learn(state.runs, run_id, value.share_with)

    @app.get("/handoffs")
    async def handoffs(request: Request, before: str | None = None):
        return request.app.state.architect.handoffs.list(before)

    @app.post("/handoffs/{handoff_id}/decision")
    async def decide_handoff(handoff_id: str, value: HandoffDecision, request: Request):
        # Operator action only: the one place a handoff can start.
        state, handoffs = request.app.state, request.app.state.architect.handoffs
        if value.approve:
            await connect_local(handoffs.row(handoff_id)["agent_id"], request)
        return await handoffs.decide(state.runs, handoff_id, value)

    @app.post("/handoffs/{handoff_id}/accept")
    async def accept_handoff(handoff_id: str, request: Request):
        return request.app.state.architect.handoffs.accept(handoff_id)

    @app.post("/handoffs/{handoff_id}/changes")
    async def change_handoff(handoff_id: str, value: ChangeRequest, request: Request):
        await connect_local("arogo", request)
        state = request.app.state
        return await state.architect.handoffs.changes(state.runs, handoff_id, value)

    @app.post("/agents/{agent_id}/stop")
    async def stop(agent_id: str, request: Request):
        # Operator action only; chat text and model output cannot reach it.
        request.app.state.runs.stop(agent_id)
        return {"agent_id": agent_id, "stopping": True}

    @app.get("/agents/{agent_id}/messages")
    async def history(
        agent_id: str,
        request: Request,
        after_id: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
        latest: bool = False,
        before_id: Annotated[int | None, Query(ge=1)] = None,
    ):
        store = request.app.state.engine.store
        store.agent(agent_id)
        return store.history(agent_id, after_id, limit, latest=latest, before_id=before_id)

    @app.get("/runs/{run_id}")
    async def run(run_id: str, request: Request):
        return request.app.state.engine.store.run(run_id)

    @app.get("/agent-proposals")
    async def proposals(request: Request):
        return [public_proposal(p) for p in request.app.state.engine.store.proposals()]

    @app.get("/agent-proposals/{proposal_id}")
    async def proposal(proposal_id: str, request: Request):
        return public_proposal(request.app.state.engine.store.proposal(proposal_id))

    @app.post("/agent-proposals/{proposal_id}/decision")
    async def decide(proposal_id: str, approval: Approval, request: Request):
        return request.app.state.architect.decide(proposal_id, approval.approve)

    @app.get("/skills")
    async def skill_catalog(request: Request):
        return request.app.state.architect.skill_catalog()

    @app.post("/skills/{skill_id}/revisions/{revision}/decision")
    async def decide_skill(skill_id: str, revision: int, approval: SkillApproval, request: Request):
        store = request.app.state.engine.store
        return public_skill(
            store.decide_skill(skill_id, revision, approval.approve, approval.digest)
        )

    @app.post("/skill-assignments/{assignment_id}/decision")
    async def decide_assignment(assignment_id: str, approval: Approval, request: Request):
        return request.app.state.engine.store.decide_assignment(assignment_id, approval.approve)

    @app.post("/agents/{agent_id}/skills", response_model=AgentConfig)
    async def add_skill(agent_id: str, choice: SkillChoice, request: Request):
        # Operator action only; skills are instructions and never grant tools.
        store = request.app.state.engine.store
        return store.add_skill(agent_id, choice.skill_id, choice.revision)

    @app.delete("/agents/{agent_id}/skills/{skill_id}", response_model=AgentConfig)
    async def remove_skill(agent_id: str, skill_id: str, request: Request):
        return request.app.state.engine.store.remove_skill(agent_id, skill_id)

    site = ui_path or Path(__file__).parent / "web"
    if (site / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=site / "assets"), name="ui-assets")

        @app.get("/", include_in_schema=False)
        async def index():
            return FileResponse(
                site / "index.html",
                headers={
                    "Cache-Control": "no-store",
                    "Content-Security-Policy": "default-src 'self'; script-src 'self'; "
                    "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
                    "X-Content-Type-Options": "nosniff",
                },
            )

    return app
