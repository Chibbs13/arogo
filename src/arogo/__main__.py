"""One loopback process serves the built messaging app and the existing API."""

import argparse
import os
from pathlib import Path

import uvicorn

from .api import create_app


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
    os.environ["AROGO_OLLAMA_MODEL"] = args.model
    print(f"Open Arogo at http://127.0.0.1:{args.port}", flush=True)
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, workers=1)


if __name__ == "__main__":
    main()
