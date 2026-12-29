"""Copy the portable Windows build into the user's profile. Never touches Arogo's data."""

import os
import shutil
import sys
from pathlib import Path

from .errors import ArogoError
from .instance import single_instance

START = "Start Arogo.cmd"


def is_build(folder: Path) -> bool:
    return (folder / START).is_file() and (folder / "python/python.exe").is_file()


def install(source: Path, target: Path, database: Path) -> bool:
    """Put the build in `source` at `target`; True when it replaced an earlier version. The
    earlier version stays in place until the new one is completely copied."""
    if not is_build(source):
        raise ArogoError("install_source", "Run Install Arogo from the extracted zip folder.")
    if target.resolve() == source.resolve():
        raise ArogoError("install_source", "Arogo is already installed here.")
    if target.exists() and not is_build(target):
        raise ArogoError(
            "install_target", f"{target} holds something other than Arogo; nothing was changed."
        )
    new, old = (target.with_name(f"{target.name}.{part}") for part in ("new", "old"))
    with single_instance(database):
        target.parent.mkdir(parents=True, exist_ok=True)
        for leftover in (new, old):  # From an interrupted installation.
            if leftover.exists():
                shutil.rmtree(leftover)
        # copyfile copies contents only: the user chose to install these files, so Windows does
        # not ask again about each one having come from the internet.
        ignored = shutil.ignore_patterns("__pycache__", "Install Arogo.cmd")
        shutil.copytree(source, new, copy_function=shutil.copyfile, ignore=ignored)
        replaced = target.exists()
        if replaced:
            target.rename(old)
        try:
            new.rename(target)
        except OSError:
            if replaced:
                old.rename(target)
            raise
        shutil.rmtree(old, ignore_errors=True)
    return replaced


def shortcut(target: Path, menu: Path) -> None:
    import win32com.client

    menu.mkdir(parents=True, exist_ok=True)
    link = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(menu / "Arogo.lnk"))
    link.TargetPath = str(target / START)
    link.WorkingDirectory = str(target)
    link.Description = "Open Arogo"
    link.Save()


def main() -> None:
    local = Path(os.environ["LOCALAPPDATA"])
    target = local / "Programs/Arogo"
    try:
        replaced = install(
            Path(sys.executable).resolve().parent.parent, target, local / "Arogo/arogo.sqlite3"
        )
        shortcut(target, Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs")
    except ArogoError as exc:
        busy = exc.code == "instance_running"
        sys.exit("Arogo is running. Close its window, then try again." if busy else exc.message)
    except OSError as exc:
        sys.exit(f"Arogo could not be installed: {exc}. Your data was not changed.")
    print(
        "Arogo is updated." if replaced else "Arogo is installed.", "Open it from the Start menu."
    )


if __name__ == "__main__":
    main()
