import os
from contextlib import contextmanager
from pathlib import Path

from .errors import ArogoError


def default_database() -> Path:
    return Path(os.environ.get("AROGO_DB_PATH", "data/arogo.sqlite3"))


def command() -> str:
    """How this copy of Arogo is started, for messages that tell the operator what to run."""
    return os.environ.get("AROGO_COMMAND", "python -m arogo")


@contextmanager
def single_instance(db_path: Path):
    """An OS-released lock prevents recovery from touching another server's runs."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = Path(str(db_path.resolve()) + ".lock")
    with lock_path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)

            def acquire():
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)

            def release():
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def acquire():
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release():
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

        try:
            acquire()
        except OSError as exc:
            raise ArogoError(
                "instance_running", "Database is already in use; stop the other Arogo server.", 409
            ) from exc
        try:
            yield
        finally:
            release()
