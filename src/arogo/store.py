import sqlite3
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

from .errors import ArogoError
from .models import AgentConfig, Message, ProviderResponse


class Store:
    """Short, atomic transactions; never hold a DB transaction across inference."""

    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                sql = files("arogo").joinpath("migrations/001_initial.sql").read_text()
                db.executescript("BEGIN IMMEDIATE;\n" + sql + "\nPRAGMA user_version=1;\nCOMMIT;")
            elif version != 1:
                raise ArogoError(
                    "schema_version", "Database version unsupported; use matching Arogo."
                )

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

    def start(self, agent_id: str, content: str) -> str:
        run_id = str(uuid4())
        try:
            with self.connect() as db:
                db.execute(
                    "INSERT INTO runs(id, agent_id, status) VALUES (?, ?, 'running')",
                    (run_id, agent_id),
                )
                db.execute(
                    "INSERT INTO messages(agent_id, run_id, payload) VALUES (?, ?, ?)",
                    (agent_id, run_id, Message(role="user", content=content).model_dump_json()),
                )
        except sqlite3.IntegrityError as exc:
            raise ArogoError(
                "agent_busy", "Agent already has an active run; wait and retry.", 409
            ) from exc
        return run_id

    def append(self, agent_id: str, run_id: str, message: Message) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO messages(agent_id, run_id, payload) VALUES (?, ?, ?)",
                (agent_id, run_id, message.model_dump_json()),
            )

    def context(self, agent_id: str, run_id: str, byte_limit: int) -> tuple[Message, ...]:
        query = """
            FROM messages m JOIN runs r ON r.id=m.run_id
            WHERE m.agent_id=? AND (r.status='succeeded' OR r.id=?)
        """
        with self.connect() as db:
            size = db.execute(
                "SELECT COALESCE(SUM(length(CAST(payload AS BLOB))), 0) " + query,
                (agent_id, run_id),
            ).fetchone()[0]
            if size > byte_limit:
                raise ArogoError(
                    "context_limit",
                    "History exceeds context limit; start with a new agent identity.",
                )
            rows = db.execute(
                "SELECT payload " + query + " ORDER BY m.id", (agent_id, run_id)
            ).fetchall()
        return tuple(Message.model_validate_json(row["payload"]) for row in rows)

    def history(self, agent_id: str, after_id: int = 0, limit: int = 100) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM messages WHERE agent_id=? AND id>? ORDER BY id LIMIT ?",
                (agent_id, after_id, limit),
            ).fetchall()
        return [
            {**dict(row), "payload": Message.model_validate_json(row["payload"]).model_dump()}
            for row in rows
        ]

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
        self, run_id: str, provider: str, model: str, response: ProviderResponse
    ) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO provider_calls
                   (run_id, provider, model, request_id, input_tokens, output_tokens, cost_usd)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id,
                    provider,
                    model,
                    response.request_id,
                    response.usage.input_tokens,
                    response.usage.output_tokens,
                    response.usage.cost_usd,
                ),
            )

    def receipt(self, run_id: str, call_id: str, tool: str, status: str, result=None) -> None:
        with self.connect() as db:
            db.execute(
                """INSERT INTO tool_receipts(run_id, call_id, tool, status, result)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(run_id, call_id) DO UPDATE SET status=excluded.status,
                   result=excluded.result""",
                (run_id, call_id, tool, status, result),
            )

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
        return {
            **dict(row),
            "provider_calls": [dict(r) for r in usage],
            "tool_receipts": [dict(r) for r in tools],
        }

    def recover(self) -> None:
        """Called once at startup by the sole application process; never replay tools."""
        with self.connect() as db:
            db.execute(
                """UPDATE tool_receipts SET status='interrupted', result='Execution interrupted.'
                   WHERE status='running'"""
            )
            db.execute(
                """UPDATE runs SET status='failed', error_code='interrupted',
                   error_message='Application stopped during execution; inspect before retrying.',
                   finished_at=strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE status='running'"""
            )
