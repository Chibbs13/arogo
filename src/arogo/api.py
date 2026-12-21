import asyncio
import os
import sqlite3
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import asdict
from importlib.resources import files
from pathlib import Path
from typing import Annotated

import httpx2 as httpx
from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .architect import (
    LEGACY_MASTER_TOOLS,
    Approval,
    Architect,
    SkillApproval,
    master_config,
    public_proposal,
    public_skill,
)
from .cloud import CloudProvider, configured_models
from .engine import Engine
from .errors import ArogoError
from .instance import single_instance
from .models import (
    AgentConfig,
    BudgetApproval,
    CloudApproval,
    ModelPreference,
    SendMessage,
    Skill,
    VoicePreference,
)
from .ollama import LocalModels, local_url
from .providers import DeterministicProvider, Provider
from .speech import MAX_AUDIO_BYTES, OfflineSpeech
from .store import Store
from .tools import ToolRegistry, default_registry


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
        path = db_path or Path(os.environ.get("AROGO_DB_PATH", "data/arogo.sqlite3"))
        async with AsyncExitStack() as resources:
            resources.enter_context(single_instance(path))
            store = Store(path)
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
            if providers is None:
                try:
                    cloud_models = configured_models()
                    for provider_id, variable in (
                        ("openai", "OPENAI_API_KEY"),
                        ("anthropic", "ANTHROPIC_API_KEY"),
                    ):
                        offers = [m for m in cloud_models if m.provider == provider_id]
                        if not offers:
                            continue
                        key = os.environ.get(variable)
                        if not key:
                            app.state.cloud_error = {
                                "code": "cloud_credentials",
                                "message": f"Configured {provider_id} requires its API key; "
                                "local chat remains available.",
                            }
                            continue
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
                except ArogoError as exc:
                    app.state.cloud_error = {"code": exc.code, "message": exc.message}
            waiting_provider = None
            app.state.provider_error = None
            selected = os.environ.get("AROGO_OLLAMA_MODEL") if providers is None else None
            if selected:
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
                configured_master = master_config("ollama", selected)
            engine = Engine(
                store,
                enabled,
                tools if tools is not None else default_registry(),
                skills,
            )
            architect = Architect(engine)
            engine.tools = architect.registry()
            if configured_master is not None:
                if configured_master.id != "arogo":
                    raise ArogoError("master_identity", "Master must have the stable ID arogo.")
                if waiting_provider is None:
                    engine.validate_agent(configured_master)
                store.seed(configured_master)
                saved = store.agent("arogo")
                if (saved.provider, saved.model) != (
                    configured_master.provider,
                    configured_master.model,
                ):
                    raise ArogoError(
                        "master_model_mismatch",
                        "Model differs from the persistent master; use its original model.",
                    )
                if (
                    saved.allowed_tools == LEGACY_MASTER_TOOLS
                    and configured_master.allowed_tools != LEGACY_MASTER_TOOLS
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
            app.state.engine = engine
            app.state.architect = architect
            app.state.waiting_provider = waiting_provider
            app.state.active_runs = {}
            app.state.stopping = {}
            speech_path = os.environ.get("AROGO_VOSK_MODEL")
            app.state.speech = speech or OfflineSpeech(Path(speech_path) if speech_path else None)
            yield

    app = FastAPI(title="Arogo", version="0.1.0", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])

    @app.middleware("http")
    async def check_origin(request: Request, call_next):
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
        return await call_next(request)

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
        enabled = request.app.state.engine.providers
        return {
            "status": "ok",
            "providers": list(enabled),
            "live_inference": any(p.capabilities.inference for p in enabled.values()),
            "provider_error": request.app.state.provider_error,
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

    @app.post("/agents/{agent_id}/messages")
    async def send(agent_id: str, message: SendMessage, request: Request):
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
        # Each send runs as a task so the operator can stop it. Cancellation reaches the
        # engine as CancelledError: the run is recorded cancelled with no retry or escalation.
        active = request.app.state.active_runs
        task = asyncio.create_task(request.app.state.engine.send(agent_id, message.content))
        if agent_id not in active:  # A concurrent send fails as agent_busy; never replace.
            active[agent_id] = task
        try:
            return await task
        except asyncio.CancelledError:
            if task.cancelled() and request.app.state.stopping.pop(agent_id, None) is task:
                return JSONResponse(
                    status_code=409,
                    content={
                        "error": {
                            "code": "cancelled",
                            "message": "Stopped by the operator; nothing was retried.",
                        }
                    },
                )
            task.cancel()  # The request itself was cancelled: stop its run as before.
            raise
        finally:
            if active.get(agent_id) is task:
                del active[agent_id]

    @app.post("/agents/{agent_id}/stop")
    async def stop(agent_id: str, request: Request):
        # Operator action only; chat text and model output cannot reach it.
        request.app.state.engine.store.agent(agent_id)
        task = request.app.state.active_runs.get(agent_id)
        if task is None or task.done():
            raise ArogoError("no_active_run", "This agent has no reply in progress.", 409)
        request.app.state.stopping[agent_id] = task
        task.cancel()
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
        store = request.app.state.engine.store
        return {
            "revisions": [public_skill(row) for row in store.skill_revisions()],
            "assignments": store.assignments(),
        }

    @app.post("/skills/{skill_id}/revisions/{revision}/decision")
    async def decide_skill(skill_id: str, revision: int, approval: SkillApproval, request: Request):
        store = request.app.state.engine.store
        return public_skill(
            store.decide_skill(skill_id, revision, approval.approve, approval.digest)
        )

    @app.post("/skill-assignments/{assignment_id}/decision")
    async def decide_assignment(assignment_id: str, approval: Approval, request: Request):
        return request.app.state.engine.store.decide_assignment(assignment_id, approval.approve)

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
