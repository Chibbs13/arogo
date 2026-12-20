import os
import sqlite3
from contextlib import asynccontextmanager
from importlib.resources import files
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .engine import Engine
from .errors import ArogoError
from .instance import single_instance
from .models import AgentConfig, SendMessage
from .providers import DeterministicProvider, Provider
from .store import Store
from .tools import ToolRegistry, default_registry


def create_app(
    db_path: Path | None = None,
    *,
    providers: dict[str, Provider] | None = None,
    tools: ToolRegistry | None = None,
    demo: AgentConfig | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        path = db_path or Path(os.environ.get("AROGO_DB_PATH", "data/arogo.sqlite3"))
        with single_instance(path):
            store = Store(path)
            store.recover()
            store.seed(
                demo
                or AgentConfig.model_validate_json(files("arogo").joinpath("demo.json").read_text())
            )
            app.state.engine = Engine(
                store,
                providers if providers is not None else {"deterministic": DeterministicProvider()},
                tools if tools is not None else default_registry(),
            )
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
    async def health():
        return {"status": "ok", "provider": "deterministic", "live_inference": False}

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

    return app
