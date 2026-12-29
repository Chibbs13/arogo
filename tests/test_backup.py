"""Backups before upgrades and once a day, and restoring one. Disposable databases only."""

import hashlib
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from importlib.resources import files
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from arogo import backup, store
from arogo.api import create_app
from arogo.errors import ArogoError
from arogo.instance import single_instance
from arogo.providers import DeterministicProvider
from arogo.store import Store

LATEST = 13


def old(path, version=12, name="Pip"):
    """A database as version `version` left it, with one agent."""
    migrations = sorted(files("arogo").joinpath("migrations").iterdir(), key=lambda f: f.name)
    with closing(sqlite3.connect(path)) as db:
        for migration in migrations[:version]:
            if migration.name.endswith(".sql"):
                db.executescript(migration.read_text())
        db.execute("INSERT INTO agents(id, config) VALUES ('pip', ?)", (f'{{"name":"{name}"}}',))
        db.execute(f"PRAGMA user_version={version}")
        db.commit()
    return path


def contents(path):
    with closing(sqlite3.connect(path)) as db:
        return list(db.iterdump()), db.execute("PRAGMA user_version").fetchone()[0]


def saved(path, kind=""):
    folder = path.parent / "backups"
    names = [p.name for p in folder.iterdir()] if folder.is_dir() else []
    return sorted(name for name in names if kind in name)


def app(path):
    return TestClient(
        create_app(path, providers={"deterministic": DeterministicProvider()}),
        base_url="http://localhost",
    )


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def broken_migration(monkeypatch, name):
    """Makes one migration fail half way, as a defect or a full disk would."""
    real = store.files

    class Broken:
        def joinpath(self, path):
            if path.endswith(name):
                return self
            return real("arogo").joinpath(path)

        def read_text(self):
            return "CREATE TABLE half_done(id); INSERT INTO missing VALUES (1);"

    monkeypatch.setattr(store, "files", lambda package: Broken())


def test_an_upgrade_is_preceded_by_a_verified_copy(tmp_path):
    path = old(tmp_path / "state.sqlite3")
    before = contents(path)
    Store(path)
    [name] = saved(path)
    assert re.fullmatch(r"state-before-upgrade-12-\d{8}T\d{6}Z\.sqlite3", name)
    assert contents(tmp_path / "backups" / name) == before
    assert contents(path)[1] == LATEST
    Store(path)
    assert saved(path) == [name]  # Nothing to upgrade, so nothing to copy.


def test_a_new_database_needs_no_copy(tmp_path):
    path = tmp_path / "state.sqlite3"
    with app(path):
        pass
    assert not (tmp_path / "backups").exists()


def test_a_copy_includes_changes_still_in_the_write_ahead_log(tmp_path):
    path = old(tmp_path / "state.sqlite3")
    with closing(sqlite3.connect(path)) as open_db:
        open_db.execute("PRAGMA journal_mode=WAL")
        open_db.execute("INSERT INTO agents(id, config) VALUES ('late', '{}')")
        open_db.commit()
        assert Path(f"{path}-wal").stat().st_size
        copy = backup.snapshot(path, "daily")
    assert "'late'" in "".join(contents(copy)[0])
    assert [p.name for p in copy.parent.iterdir()] == [copy.name]  # One self-contained file.


@pytest.mark.parametrize("problem", ["folder", "full disk", "damaged copy", "missing rows"])
def test_without_a_good_backup_the_upgrade_does_not_run(tmp_path, monkeypatch, problem):
    path = old(tmp_path / "state.sqlite3")
    before = contents(path)
    if problem == "folder":
        (tmp_path / "backups").write_text("A file where the folder should be.")
    else:

        class Copy(sqlite3.Connection):
            def backup(self, target, **options):
                if problem == "full disk":
                    target.execute("PRAGMA page_size=4096")
                    target.execute("PRAGMA max_page_count=3")
                super().backup(target, **options)
                if problem == "full disk":
                    raise sqlite3.OperationalError("database or disk is full")
                if problem == "missing rows":
                    target.execute("DELETE FROM agents")
                    target.commit()

        real = sqlite3.connect
        monkeypatch.setattr(
            backup.sqlite3, "connect", lambda *a, **k: real(*a, **{"factory": Copy, **k})
        )
        if problem == "damaged copy":
            monkeypatch.setattr(backup, "healthy", lambda path: False)
    with pytest.raises(ArogoError) as caught:
        Store(path)
    monkeypatch.undo()
    assert caught.value.code == "backup_failed" and "not upgraded" in caught.value.message
    assert contents(path) == before
    if problem != "folder":
        assert saved(path) == []  # No partial copy that could be mistaken for a good one.
        Store(path)
        assert contents(path)[1] == LATEST  # The next start simply tries again.


def test_a_damaged_database_is_not_upgraded(tmp_path):
    path = damaged(old(tmp_path / "state.sqlite3"))
    before = digest(path)
    with pytest.raises((ArogoError, sqlite3.DatabaseError)):
        Store(path)
    assert digest(path) == before and saved(path) == []


@pytest.mark.parametrize(
    ("failing", "reached"), [("012_handoffs.sql", 11), ("013_repeated_reviews.sql", 12)]
)
def test_a_failed_upgrade_names_its_backup_and_can_be_restored(
    tmp_path, monkeypatch, failing, reached
):
    path = old(tmp_path / "state.sqlite3", 11)
    before = contents(path)
    broken_migration(monkeypatch, failing)
    for _ in range(3):  # Trying again keeps the first copy; it does not pile up more.
        with pytest.raises(ArogoError) as caught:
            Store(path)
    [first, *later] = saved(path, "before-upgrade")
    assert first.startswith("state-before-upgrade-11-")
    assert [first, *later][-1] in caught.value.message
    assert len(later) == (1 if reached == 12 else 0)
    assert caught.value.code == "upgrade_failed" and "--restore" in caught.value.message
    after = contents(path)
    assert after[1] == reached and "half_done" not in "".join(after[0])
    monkeypatch.undo()
    backup.restore(path, first)
    assert without_decisions(contents(path)) == without_decisions(before)
    Store(path)
    assert contents(path)[1] == LATEST


def test_an_interrupted_upgrade_continues_at_the_next_start(tmp_path, monkeypatch):
    path = old(tmp_path / "state.sqlite3", 11)
    broken_migration(monkeypatch, "013_repeated_reviews.sql")
    with pytest.raises(ArogoError):
        Store(path)
    monkeypatch.undo()
    Store(path)
    assert contents(path)[1] == LATEST and "Pip" in "".join(contents(path)[0])


def test_one_copy_a_day_and_the_newest_seven_stay(tmp_path):
    path = tmp_path / "state.sqlite3"
    Store(path)
    folder = tmp_path / "backups"
    folder.mkdir()
    days = [f"state-daily-202601{day:02}T080000Z.sqlite3" for day in range(1, 10)]
    kept = [
        "state-before-upgrade-3-20250101T000000Z.sqlite3",
        "state-before-restore-20250101T000000Z.sqlite3",
        "other-daily-20250101T000000Z.sqlite3",
        "state-daily-notes.txt",
    ]
    for name in (*days, *kept):
        (folder / name).write_text("x")
    for _ in range(2):  # A second start on the same day adds nothing.
        with app(path) as client:
            assert client.get("/health").status_code == 200
    today = [n for n in saved(path, "state-daily-2") if n not in days]
    assert len(today) == 1 and contents(folder / today[0])[1] == LATEST
    assert saved(path, "state-daily-2") == [*days[-6:], *today]
    assert set(kept) < set(saved(path))


def test_a_failed_daily_copy_warns_removes_nothing_and_still_starts(tmp_path, capsys, monkeypatch):
    path = tmp_path / "state.sqlite3"
    Store(path)
    folder = tmp_path / "backups"
    folder.mkdir()
    days = [f"state-daily-202601{day:02}T080000Z.sqlite3" for day in range(1, 10)]
    for name in days:
        (folder / name).write_text("x")
    monkeypatch.setattr(backup, "healthy", lambda path: False)
    with app(path) as client:
        assert client.get("/health").status_code == 200
    assert "Today's backup failed" in capsys.readouterr().out
    assert saved(path) == days


def test_a_left_over_partial_copy_is_cleared(tmp_path):
    path = old(tmp_path / "state.sqlite3")
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups/state-daily-20260101T000000Z.partial.sqlite3").write_text("cut off")
    backup.snapshot(path, "daily")
    assert not saved(path, "partial")


def test_two_copies_in_one_second_are_both_kept(tmp_path):
    path = old(tmp_path / "state.sqlite3")
    copies = {backup.snapshot(path, "before-restore") for _ in range(3)}
    assert len(copies) == len(saved(path)) == 3


def without_decisions(dump):
    """What a restore must not change: everything but the approvals it withdraws."""
    drop = ("cloud_authorizations", "spending_policy", "spending_decisions")
    return [line for line in dump[0] if not any(f'"{t}"' in line for t in drop)], dump[1]


def damaged(path, start=4096):
    data = bytearray(path.read_bytes())
    data[start : 4096 * 6] = b"\x5a" * (4096 * 6 - start)
    path.write_bytes(data)
    return path


def test_restoring_brings_back_the_copy_and_saves_what_it_replaces(tmp_path):
    path = tmp_path / "state.sqlite3"
    Store(path)
    good = backup.snapshot(path, "daily")
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO agents(id, config) VALUES ('later', '{}')")
        db.commit()
    replaced, chosen = contents(path), digest(good)
    kept = backup.restore(path, good.name)
    assert contents(kept) == replaced and kept.name.startswith("state-before-restore-")
    assert without_decisions(contents(path)) == without_decisions(contents(good))
    assert digest(good) == chosen  # The backup itself is never written to.
    with app(path) as client:
        assert client.get("/health").status_code == 200
    backup.restore(path, kept)  # And back again, this time by its full path.
    assert "'later'" in "".join(contents(path)[0])


def test_a_restore_never_brings_back_paid_or_outside_approval(tmp_path):
    path = tmp_path / "state.sqlite3"
    Store(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO agents(id, config) VALUES ('pip', '{}')")
        db.execute("UPDATE spending_policy SET limit_nanos=5000000000")
        db.execute("INSERT INTO cloud_authorizations VALUES ('pip','claude','m','d','r',1)")
        db.commit()
    backup.restore(path, backup.snapshot(path, "daily"))
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT limit_nanos FROM spending_policy").fetchone() == (0,)
        assert db.execute("SELECT active FROM cloud_authorizations").fetchall() == [(0,)]
        kinds = [k for (k,) in db.execute("SELECT kind FROM spending_decisions")]
    assert kinds == ["database_restored"]


def test_an_old_backup_is_restored_then_upgraded_as_usual(tmp_path):
    path = tmp_path / "state.sqlite3"
    Store(path)
    ancient = old(tmp_path / "ancient.sqlite3", 7, "Elder")
    backup.restore(path, ancient)
    assert contents(path)[1] == 7
    Store(path)
    assert contents(path)[1] == LATEST and "Elder" in "".join(contents(path)[0])
    assert len(saved(path, "before-upgrade-7")) == 1


@pytest.mark.parametrize("start", [0, 4096])  # With and without its header.
def test_a_damaged_database_can_still_be_replaced(tmp_path, start):
    path = tmp_path / "state.sqlite3"
    Store(path)
    good = backup.snapshot(path, "daily")
    damaged(path, start)
    Path(f"{path}-wal").write_bytes(b"left over log")
    raw = digest(path)
    kept = backup.restore(path, good.name)
    assert kept.is_dir() and digest(kept / path.name) == raw  # Kept exactly as it was.
    assert (kept / f"{path.name}-wal").read_bytes() == b"left over log"
    assert without_decisions(contents(path)) == without_decisions(contents(good))


def test_a_missing_database_can_be_restored(tmp_path):
    path = tmp_path / "state.sqlite3"
    Store(path)
    good = backup.snapshot(path, "daily")
    for file in tmp_path.glob("state.sqlite3*"):
        file.unlink()
    log = Path(f"{path}-wal")
    log.write_bytes(b"left over log")
    assert backup.restore(path, good.name) is None
    assert not log.exists()  # Never applied to the restored database.
    assert contents(path)[1] == LATEST


@pytest.mark.parametrize("choice", ["missing", "damaged", "foreign", "newer", "itself", "empty"])
def test_an_unusable_choice_changes_nothing(tmp_path, choice):
    path = tmp_path / "state.sqlite3"
    Store(path)
    source = tmp_path / "choice.sqlite3"
    if choice == "damaged":
        damaged(old(source))
    elif choice == "foreign":
        with closing(sqlite3.connect(source)) as db:
            db.executescript("CREATE TABLE notes(id); PRAGMA user_version=3;")
    elif choice == "newer":
        old(source)
        with closing(sqlite3.connect(source)) as db:
            db.execute(f"PRAGMA user_version={LATEST + 1}")
    elif choice == "itself":
        source = path
    elif choice == "empty":
        source.touch()
    before = contents(path)
    with pytest.raises(ArogoError) as caught:
        backup.restore(path, source)
    assert caught.value.code == "restore_refused"
    assert contents(path) == before and not saved(path)


@pytest.mark.parametrize("step", ["save", "swap"])
def test_a_failed_restore_leaves_the_database_as_it_was(tmp_path, monkeypatch, step):
    path = tmp_path / "state.sqlite3"
    Store(path)
    good = backup.snapshot(path, "daily")
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO agents(id, config) VALUES ('later', '{}')")
        db.commit()
    before = contents(path)

    def fail(*args, **options):
        raise OSError("disk full")

    real = os.replace
    if step == "save":
        monkeypatch.setattr(backup, "snapshot", fail)
        monkeypatch.setattr(backup.shutil, "copy2", fail)
    else:
        monkeypatch.setattr(
            backup.os, "replace", lambda a, b: fail() if Path(b) == path else real(a, b)
        )
    with pytest.raises(ArogoError) as caught:
        backup.restore(path, good.name)
    monkeypatch.undo()
    assert caught.value.code == "restore_failed" and contents(path) == before
    assert not list(tmp_path.glob("*partial*"))


def command(path, *arguments):
    environment = {k: v for k, v in os.environ.items() if not k.startswith("AROGO_")}
    return subprocess.run(
        [sys.executable, "-m", "arogo", *arguments],
        env=environment | {"AROGO_DB_PATH": str(path)},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_restore_command(tmp_path):
    path = tmp_path / "state.sqlite3"
    Store(path)
    empty = command(path, "--restore")
    assert empty.returncode == 0 and "No backups yet" in empty.stdout
    good = backup.snapshot(path, "daily")
    listed = command(path, "--restore")
    assert (
        listed.returncode == 0 and good.name in listed.stdout and str(good.parent) in listed.stdout
    )
    before = contents(path)
    with single_instance(path):
        busy = command(path, "--restore", good.name)
    assert busy.returncode == 1 and "Close its window first" in busy.stderr
    assert contents(path) == before
    wrong = command(path, "--restore", "nope.sqlite3")
    assert wrong.returncode == 1 and "Traceback" not in wrong.stderr
    done = command(path, "--restore", good.name)
    assert done.returncode == 0 and "Restored" in done.stdout and "before-restore" in done.stdout


def test_a_failed_upgrade_stops_the_start_with_a_plain_message(tmp_path):
    path = old(tmp_path / "state.sqlite3")
    (tmp_path / "backups").write_text("in the way")
    code = (
        "import sys; from arogo import __main__ as m; m.Path.is_file=lambda s: True;"
        "sys.argv=['arogo','--model','x','--port',sys.argv[1]]; m.main()"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, "18533"],
        env={k: v for k, v in os.environ.items() if not k.startswith("AROGO_")}
        | {"AROGO_DB_PATH": str(path)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode and "not upgraded" in result.stderr
    assert "Traceback" not in result.stderr
    assert contents(path)[1] == 12
