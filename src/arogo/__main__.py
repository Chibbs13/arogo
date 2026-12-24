"""One loopback process serves the built messaging app and the existing API."""

import argparse
import os
import socket
import sys
from pathlib import Path

import uvicorn

from .api import create_app
from .errors import ArogoError
from .instance import default_database, single_instance


def refuse_second_server(port: int, database: Path) -> None:
    """Stop before opening the database. The server takes the same lock again when it starts."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
    except OSError:
        pass  # Nothing is listening.
    else:
        sys.exit(
            f"Port {port} is already in use. If that is Arogo, open http://127.0.0.1:{port}; "
            "to restart it, close its window first."
        )
    try:
        with single_instance(database):
            pass
    except ArogoError:
        sys.exit("Arogo is already running with this database. Close its window first.")


def main():
    parser = argparse.ArgumentParser(description="Open Arogo's local messaging application.")
    parser.add_argument(
        "--model",
        default=os.environ.get("AROGO_OLLAMA_MODEL"),
        help="An installed, explicitly selected local Ollama model",
    )
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not args.model:
        parser.error(
            "Choose your installed local model with --model, for example qwen3.5:9b-q4_K_M."
        )
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535.")
    if not (Path(__file__).parent / "web/index.html").is_file():
        parser.error(
            "Build the interface first: npm --prefix frontend ci && npm --prefix frontend run build"
        )
    refuse_second_server(args.port, default_database())
    os.environ["AROGO_OLLAMA_MODEL"] = args.model
    print(f"Open Arogo at http://127.0.0.1:{args.port}", flush=True)
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, workers=1)


if __name__ == "__main__":
    main()
