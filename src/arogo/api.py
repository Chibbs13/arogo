import os
import sqlite3
from contextlib import AsyncExitStack, asynccontextmanager
from importlib.resources import files
from pathlib import Path
from typing import Annotated

import httpx2 as httpx
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .architect import Approval, Architect, master_config, public_proposal
from .engine import Engine
from .errors import ArogoError
from .instance import single_instance
from .models import AgentConfig, SendMessage, Skill
from .ollama import OllamaProvider, local_url
from .providers import DeterministicProvider, Provider
from .store import Store
from .tools import ToolRegistry, default_registry


def create_app(
    db_path: Path | None = None,
    *,
    providers: dict[str, Provider] | None = None,
    tools: ToolRegistry | None = None,
    demo: AgentConfig | None = None,
    master: AgentConfig | None = None,
    skills: dict[str, Skill] | None = None,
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
                provider = OllamaProvider(client, selected)
                await provider.verify()
                enabled["ollama"] = provider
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
            app.state.engine = engine
            app.state.architect = architect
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
        }

    @app.get("/agents", response_model=list[AgentConfig])
    async def agents(request: Request):
        return request.app.state.engine.store.agents()

    @app.post("/agents/{agent_id}/messages")
    async def send(agent_id: str, message: SendMessage, request: Request):
        return await request.app.state.engine.send(agent_id, message.content)

    @app.get("/agents/{agent_id}/messages")
    async def history(
        agent_id: str,
        request: Request,
        after_id: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
    ):
        store = request.app.state.engine.store
        store.agent(agent_id)
        return store.history(agent_id, after_id, limit)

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

    return app
