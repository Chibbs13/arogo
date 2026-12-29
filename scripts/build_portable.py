"""Build the Windows zip: Python, pinned dependencies, Arogo and its built interface.

Run on Windows after building the frontend. The result goes to dist/ and is never published.
"""

import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
from importlib.metadata import distributions
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent.parent
PYTHON = "3.14.11"
# Published at https://www.python.org/downloads/release/python-31411/
PYTHON_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
PINS = ROOT / "requirements-dev.txt"


def download() -> bytes:
    url = f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-embed-amd64.zip"
    with urlopen(url, timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != PYTHON_SHA256:
        sys.exit("The downloaded Python does not match its published checksum.")
    return data


def pip(*args) -> None:
    subprocess.run([sys.executable, "-m", "pip", "--quiet", *map(str, args)], check=True)


def main() -> None:
    if sys.platform != "win32":
        sys.exit("Build the Windows zip on Windows.")
    if not (ROOT / "src/arogo/web/index.html").is_file():
        sys.exit("Build the interface first: npm --prefix frontend run build")
    if not (ROOT / "src/arogo/web/assets/third-party-notices.txt").is_file():
        sys.exit("The interface build is incomplete: its third-party notices are missing.")
    with TemporaryDirectory(prefix="arogo-portable-") as temporary:
        work = Path(temporary)
        app = work / "Arogo"
        (work / "python.zip").write_bytes(download())
        with zipfile.ZipFile(work / "python.zip") as archive:
            archive.extractall(app / "python")
        major = "".join(PYTHON.split(".")[:2])
        # This file also makes Python ignore PYTHONPATH, PYTHONHOME and the user's own packages.
        (app / f"python/python{major}._pth").write_text(
            f"python{major}.zip\n.\nLib\\site-packages\nimport site\n"
        )
        # A clean copy, so nothing left over in build/ reaches the package.
        source = work / "source"
        clean = shutil.ignore_patterns("__pycache__", "*.egg-info")
        shutil.copytree(ROOT / "src", source / "src", ignore=clean)
        for name in ("pyproject.toml", "README.md", "LICENSE"):
            shutil.copyfile(ROOT / name, source / name)
        pip("wheel", "--no-deps", "--wheel-dir", work, source)
        packages = app / "python/Lib/site-packages"
        pip(
            *("install", "--target", packages, "--constraint", PINS, "--no-compile"),
            *("--only-binary=:all:", "--platform=win_amd64", "--implementation=cp"),
            *(f"--python-version={PYTHON}", next(work.glob("arogo-*.whl"))),
        )
        shutil.rmtree(packages / "bin", ignore_errors=True)  # Launchers tied to this computer.
        # pip records the folder it installed from, which names this computer's user.
        next(packages.glob("arogo-*.dist-info/direct_url.json")).unlink()
        pinned = dict(re.findall(r"^([\w.-]+)==([^\s;]+)", PINS.read_text(), re.M))
        pinned = {name.lower().replace("_", "-"): version for name, version in pinned.items()}
        for package in distributions(path=[str(packages)]):
            name = package.name.lower().replace("_", "-")
            if name == "arogo":
                version = package.version
            elif pinned.get(name) != package.version:
                sys.exit(f"{package.name} {package.version} is not pinned in {PINS.name}.")
        for file in (ROOT / "portable").iterdir():
            text = file.read_text(encoding="utf-8")
            (app / file.name).write_text(text, encoding="utf-8", newline="\r\n")
        shutil.copyfile(ROOT / "LICENSE", app / "LICENSE.txt")
        (ROOT / "dist").mkdir(exist_ok=True)
        result = ROOT / f"dist/Arogo-{version}-windows.zip"
        with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(app.rglob("*")):
                if file.is_file():
                    archive.write(file, file.relative_to(work))
    digest = hashlib.sha256(result.read_bytes()).hexdigest()
    print(f"{result} ({result.stat().st_size / 1e6:.1f} MB)\nSHA-256 {digest}")


if __name__ == "__main__":
    main()
