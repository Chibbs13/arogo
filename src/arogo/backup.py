"""Verified local copies of the database: before every upgrade, once a day, before a restore."""

import os
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from itertools import zip_longest
from pathlib import Path

from .errors import ArogoError
from .instance import single_instance

DAILY = 7  # Daily copies kept. Copies made before an upgrade or a restore are never removed.
SIDE_FILES = ("-wal", "-shm")


def folder(path: Path) -> Path:
    return path.parent / "backups"


def existing(path: Path, kind: str = "") -> list[Path]:
    """This database's finished copies of that kind, oldest first."""
    name = re.compile(
        re.escape(path.stem) + rf"-({kind or '.+'})-(\d{{8}}T\d{{6}}Z(?:-\d+)?)\.sqlite3"
    )
    found = [(m[2], p) for p in folder(path).glob("*.sqlite3") if (m := name.fullmatch(p.name))]
    return [p for _, p in sorted(found)]


def free_name(path: Path, kind: str, suffix: str = ".sqlite3") -> Path:
    base = f"{path.stem}-{kind}-{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    number, name = 1, folder(path) / (base + suffix)
    while name.exists():
        number += 1
        name = folder(path) / f"{base}-{number}{suffix}"
    return name


def opened(path: Path, mode: str = "ro"):
    """Never creates a database, unlike a plain connection."""
    uri = f"{path.resolve().as_uri()}?mode={mode}"
    return closing(sqlite3.connect(uri, uri=True, timeout=5))


def healthy(path: Path) -> bool:
    with opened(path) as db:
        return db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def rows(db) -> dict:
    tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    count = {t: db.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for (t,) in tables}
    return count | {"user_version": db.execute("PRAGMA user_version").fetchone()[0]}


def copy(source: Path, target: Path) -> None:
    """One self-contained file, checked against its source. SQLite writes it to disk."""
    target.unlink(missing_ok=True)
    try:
        with opened(source, "rw") as old:
            with closing(sqlite3.connect(target)) as new:
                old.backup(new)
                new.execute("PRAGMA journal_mode=DELETE")
            with opened(target) as new:
                same = rows(old) == rows(new)
        if not (same and healthy(target)):
            raise sqlite3.DatabaseError("The copy does not match a healthy database.")
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def snapshot(path: Path, kind: str) -> Path:
    try:
        folder(path).mkdir(exist_ok=True)
        for left in folder(path).glob(f"{path.stem}-*.partial.sqlite3"):
            left.unlink()  # Cut off by a crash; a finished copy never has this name.
        name = free_name(path, kind)
        partial = name.with_suffix(".partial.sqlite3")
        copy(path, partial)
        os.replace(partial, name)
        return name
    except (OSError, sqlite3.Error) as exc:
        raise ArogoError("backup_failed", f"The backup could not be made: {exc}", 500) from exc


def same(first: Path, second: Path) -> bool:
    with opened(first) as a, opened(second) as b:
        return all(x == y for x, y in zip_longest(a.iterdump(), b.iterdump()))


def before_upgrade(path: Path, version: int) -> Path:
    """Must succeed, or the upgrade does not run."""
    earlier = existing(path, f"before-upgrade-{version}")
    try:
        name = snapshot(path, f"before-upgrade-{version}")
        if earlier and same(earlier[-1], name):
            name.unlink()  # The last attempt failed and nothing changed since.
            return earlier[-1]
        return name
    except (ArogoError, OSError, sqlite3.Error) as exc:
        raise ArogoError(
            "backup_failed",
            f"Your database was not upgraded, because it could not be backed up first. {exc} "
            f"Check that there is free space and that {folder(path)} is a writable folder.",
            500,
        ) from exc


def daily(path: Path) -> None:
    """At startup, unless today has one. A failure is reported and never stops the start."""
    today = f"{datetime.now(UTC):%Y%m%d}"
    if any(f"-daily-{today}T" in p.name for p in existing(path, "daily")):
        return
    try:
        snapshot(path, "daily")
        for extra in existing(path, "daily")[:-DAILY]:
            extra.unlink()
    except (ArogoError, OSError) as exc:
        print(f"Warning: Today's backup failed. Arogo continues without it. {exc}", flush=True)


def check(path: Path, source: Path) -> None:
    from .store import MIGRATIONS  # The store itself needs this module to upgrade.

    problem = None
    try:
        if not source.is_file():
            problem = "There is no such backup file."
        elif path.exists() and source.samefile(path):
            problem = "That is the database in use, not a backup."
        elif not healthy(source):
            problem = "That file is damaged."
        else:
            with opened(source) as db:
                found = rows(db)
            if not {"agents", "runs", "messages"} <= set(found):
                problem = "That file is not an Arogo database."
            elif not 1 <= found["user_version"] <= len(MIGRATIONS):
                problem = "That backup was made by a newer version of Arogo."
    except (OSError, sqlite3.Error):
        problem = "That file is damaged or is not an Arogo database."
    if problem:
        raise ArogoError("restore_refused", f"{problem} Nothing was changed.")


def set_aside(path: Path) -> Path:
    """Saves the database being replaced: a checked copy, or its raw files if it is damaged.
    Works from the raw copy, because opening a damaged database could change it."""
    folder(path).mkdir(exist_ok=True)
    raw = free_name(path, "before-restore", "-damaged")
    raw.mkdir()
    try:
        for file in (path, *(Path(f"{path}{s}") for s in SIDE_FILES)):
            if file.exists():
                shutil.copy2(file, raw)
    except OSError:
        shutil.rmtree(raw, ignore_errors=True)
        raise
    name = free_name(path, "before-restore")
    trial = raw.with_name(raw.name + "-trial")
    try:
        shutil.copytree(raw, trial)
        partial = name.with_suffix(".partial.sqlite3")
        copy(trial / path.name, partial)
        os.replace(partial, name)
    except (OSError, sqlite3.Error):
        return raw
    finally:
        shutil.rmtree(trial, ignore_errors=True)
    shutil.rmtree(raw, ignore_errors=True)
    return name


def withdraw_approvals(path: Path, source: Path) -> None:
    """An older copy may lack later spending and still hold approvals withdrawn since. Paid use
    and sending work to an outside provider therefore need the operator's approval again."""
    with closing(sqlite3.connect(path)) as db, db:
        if db.execute("PRAGMA user_version").fetchone()[0] >= 8:  # When these tables arrived.
            db.execute("UPDATE spending_policy SET limit_nanos=0, revision=revision+1")
            db.execute("UPDATE cloud_authorizations SET active=0")
            db.execute(
                "INSERT INTO spending_decisions(kind, decision) "
                "VALUES ('database_restored', json_object('backup', ?))",
                (source.name,),
            )


def restore(path: Path, choice: str | Path) -> Path | None:
    """Replaces the database with a backup while Arogo is stopped. Returns where the replaced
    one was saved. The backup file is only read."""
    source = Path(choice)
    if source.name == str(choice):
        source = folder(path) / source
    with single_instance(path):
        check(path, source)
        incoming = path.with_name(f"{path.stem}-restoring.partial.sqlite3")
        try:
            saved = set_aside(path) if path.exists() else None
            copy(source, incoming)
            withdraw_approvals(incoming, source)
            try:  # Moves anything left in the old log into the old file.
                with opened(path, "rw") as db:
                    db.execute("PRAGMA journal_mode=DELETE")
            except sqlite3.Error:
                pass  # Missing or damaged; its raw files are already saved.
            for suffix in SIDE_FILES:  # An old log must never be applied to the restored file.
                Path(f"{path}{suffix}").unlink(missing_ok=True)
            os.replace(incoming, path)
        except (OSError, sqlite3.Error) as exc:
            incoming.unlink(missing_ok=True)
            raise ArogoError(
                "restore_failed", f"The backup was not restored: {exc}. Your database is unchanged."
            ) from exc
    return saved
