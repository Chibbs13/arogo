"""One loopback process serves the built messaging app and the existing API."""

import argparse
import os
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from . import backup
from .api import create_app
from .errors import ArogoError
from .instance import command, default_database, single_instance
from .store import Store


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


def upgrade(database: Path) -> None:
    """Back up and upgrade an existing database here, where a failure can be explained."""
    try:
        with single_instance(database):
            Store(database)
    except ArogoError as exc:
        sys.exit(exc.message)
    except sqlite3.DatabaseError as exc:
        sys.exit(
            f"The database {database} cannot be read: {exc}. "
            f"To see your backups, run: {command()} --restore"
        )


def restore(database: Path, choice: str) -> None:
    if not choice:
        found = backup.existing(database)
        print(f"Backups in {backup.folder(database)}:" if found else "No backups yet.")
        for file in found:
            print(f"  {file.name}")
        if found:
            print(f"Close Arogo, then run: {command()} --restore FILE")
        return
    try:
        saved = backup.restore(database, choice)
    except ArogoError as exc:
        busy = exc.code == "instance_running"
        sys.exit("Arogo is running. Close its window first." if busy else exc.message)
    print(f"Restored {choice}.")
    if saved:
        print(f"The database it replaced is saved in {saved}")
    print(
        "Agents, history and tool permissions are as they were at that time; review the "
        "permissions if you changed any since. Paid spending is set to $0, and outside "
        "providers need your approval again."
    )


def open_browser(port: int) -> None:
    for _ in range(240):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        except OSError:
            time.sleep(0.25)
        else:
            webbrowser.open(f"http://127.0.0.1:{port}")
            return


def main():
    parser = argparse.ArgumentParser(description="Open Arogo's local messaging application.")
    parser.add_argument(
        "--model",
        default=os.environ.get("AROGO_OLLAMA_MODEL"),
        help="An installed local Ollama model; without it, Arogo keeps the one it already uses",
    )
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--open", action="store_true", help="Open the browser once Arogo is ready")
    parser.add_argument(
        "--restore",
        nargs="?",
        const="",
        metavar="FILE",
        help="Replace the database with a backup while Arogo is closed; without FILE, list them",
    )
    args = parser.parse_args()
    if args.restore is not None:
        return restore(default_database(), args.restore)
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535.")
    if not (Path(__file__).parent / "web/index.html").is_file():
        parser.error(
            "Build the interface first: npm --prefix frontend ci && npm --prefix frontend run build"
        )
    refuse_second_server(args.port, default_database())
    if default_database().exists():
        upgrade(default_database())
    if args.model:
        os.environ["AROGO_OLLAMA_MODEL"] = args.model
    print(f"Open Arogo at http://127.0.0.1:{args.port}", flush=True)
    if args.open:
        threading.Thread(target=open_browser, args=(args.port,), daemon=True).start()
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, workers=1)


if __name__ == "__main__":
    main()
