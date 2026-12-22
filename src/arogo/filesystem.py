"""Confined native file operations. All paths are relative to reviewed resources."""

import ctypes
import hashlib
import os
import re
import stat
import time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from uuid import uuid4

from pydantic import Field, field_validator

from .errors import ArogoError, reject
from .models import Identifier, Model
from .tools import Result, Tool

MAX_FILE = 262_144
PROTECTED = {
    ".git",
    ".aws",
    ".ssh",
    ".azure",
    ".gnupg",
    ".codex",
    ".agents",
    "node_modules",
    "__pycache__",
    ".venv",
    "data",
    "credentials",
    "secrets",
    ".netrc",
    "_netrc",
    ".npmrc",
    ".pypirc",
    ".git-credentials",
    ".config",
    ".bashrc",
    ".bash_profile",
    ".profile",
    ".zshrc",
    ".zprofile",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
}


def parts(path):
    if len(path) > 512 or "\\" in path or ":" in path or "\x00" in path or path.startswith("/"):
        reject("path_denied", "Use a relative path within the approved workspace.")
    result = PurePosixPath(path).parts
    for name in result:
        lower = name.casefold()
        if (
            name == ".."
            or name.rstrip(" .") != name
            or any(ord(c) < 32 for c in name)
            or lower in PROTECTED
            or lower.startswith(".env")
            or lower.endswith((".pem", ".key", ".pfx", ".p12", ".sqlite3", ".sqlite", ".db"))
            or re.fullmatch(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", lower)
        ):
            reject(
                "path_denied", "Protected, ambiguous or parent paths are not accessible to tools."
            )
    return result


def validate_root(path):
    """Apply the file-component policy to a root, including its ancestors."""
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        reject("path_denied", "Workspace must be an absolute local directory.")
    for name in path.parts[1:]:
        parts(name)


def identity(path):
    info = os.stat(path, follow_symlinks=False)
    return f"{info.st_dev}:{info.st_ino}"


def linked(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def win_open(path, *, directory=False, create=False):
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel.CreateFileW.restype = wintypes.HANDLE
    handle = kernel.CreateFileW(
        str(path),
        0x40000000 if create else 0x80 if directory else 0x80000000,
        0 if create else 3,
        None,
        1 if create else 3,
        0x00200000 | (0x02000000 if directory else 0),
        None,
    )
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    class Attributes(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

    attributes = Attributes()
    kernel.GetFileInformationByHandleEx.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    if (
        not kernel.GetFileInformationByHandleEx(
            handle, 9, ctypes.byref(attributes), ctypes.sizeof(attributes)
        )
        or attributes.attributes & 0x400
    ):
        kernel.CloseHandle(handle)
        reject("path_denied", "Reparse points and symbolic links cannot be followed.")
    return handle, kernel.CloseHandle


class Workspace:
    def __init__(self, resource):
        self.root = Path(resource["config"]["path"])
        self.expected = resource["config"]["identity"]

    @contextmanager
    def parent(self, path):
        names = parts(path)
        # Recheck stored resources too: old approvals and changed ancestor aliases
        # must not bypass the current policy. Handle/identity checks below remain.
        validate_root(self.root)
        validate_root(self.root.resolve(strict=True))
        handles = []
        try:
            if os.name == "nt":
                # Deny directory deletion/rename while each component is held. Opening
                # the ancestors too prevents an ancestor being swapped for a junction.
                current = Path(self.root.anchor)
                for component in (*self.root.parts[1:], *names[:-1]):
                    current /= component
                    handle, close = win_open(current, directory=True)
                    handles.append((handle, close))
                if identity(self.root) != self.expected:
                    reject("resource_changed", "Workspace identity changed; review it again.")
                yield None, self.root.joinpath(*names), names[-1] if names else "."
            else:
                descriptor = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                handles.append((descriptor, os.close))
                info = os.fstat(descriptor)
                if f"{info.st_dev}:{info.st_ino}" != self.expected:
                    reject("resource_changed", "Workspace identity changed; review it again.")
                for name in names[:-1]:
                    descriptor = os.open(
                        name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor
                    )
                    handles.append((descriptor, os.close))
                yield descriptor, self.root.joinpath(*names), names[-1] if names else "."
        finally:
            for handle, close in reversed(handles):
                close(handle)

    def open_file(self, parent, absolute, name, *, create=False):
        if os.name == "nt":
            import msvcrt

            handle, close = win_open(absolute, create=create)
            try:
                fd = msvcrt.open_osfhandle(
                    handle, os.O_BINARY | (os.O_WRONLY if create else os.O_RDONLY)
                )
            except BaseException:
                close(handle)
                raise
        else:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL if create else os.O_RDONLY
            fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            os.close(fd)
            reject("path_denied", "Only regular files with one link can be accessed.")
        return os.fdopen(fd, "wb" if create else "rb")

    def read(self, path):
        try:
            with self.parent(path) as (parent, absolute, name):
                with self.open_file(parent, absolute, name) as stream:
                    data = stream.read(MAX_FILE + 1)
        except FileNotFoundError:
            reject(
                "file_missing",
                "File is missing; list or search the approved workspace before reading again.",
                recoverable=True,
            )
        if len(data) > MAX_FILE:
            reject("file_limit", "File exceeds the 256 KiB native operation limit.")
        return data

    def entries(self, path):
        with self.parent(path) as (parent, absolute, name):
            if os.name == "nt":
                handle, close = win_open(absolute, directory=True)
                directory = absolute
            else:
                handle = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                close = os.close
                directory = handle
            try:
                result = []
                with os.scandir(directory) as entries:
                    for count, entry in enumerate(entries):
                        if count >= 2000:
                            reject(
                                "file_limit",
                                "Directory exceeds 2,000 entries; choose a narrower scope.",
                            )
                        try:
                            parts(entry.name)
                        except ArogoError:
                            continue
                        info = entry.stat(follow_symlinks=False)
                        if linked(info):
                            continue
                        if stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode):
                            result.append((entry.name, stat.S_ISDIR(info.st_mode), info.st_size))
                return sorted(result)
            finally:
                close(handle)

    def makedirs(self, path):
        """Create the missing parent directories of path, one checked component at a time;
        an existing link or file in the way fails when the next component is opened.
        Returns whether it created any; a failure after creating one has an effect."""
        names = parts(path)
        created = False
        try:
            for depth in range(1, len(names)):
                with self.parent("/".join(names[:depth])) as (parent, absolute, name):
                    try:
                        if parent is None:
                            os.mkdir(absolute)
                        else:
                            os.mkdir(name, 0o700, dir_fd=parent)
                        created = True
                    except FileExistsError:
                        pass
        except BaseException as exc:
            if created:
                exc.no_effect = False
            raise
        return created

    def write(self, path, data, expected=None):
        if len(data) > MAX_FILE:
            reject("file_limit", "File exceeds 256 KiB.")
        with self.parent(path) as (parent, absolute, name):
            temp = f".arogo-{uuid4().hex}.tmp"
            temporary = absolute.parent / temp
            try:
                with self.open_file(parent, temporary, temp, create=True) as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                if expected is None:
                    # link is create-if-absent; unlike replace it cannot overwrite.
                    os.link(
                        temporary if parent is None else temp,
                        absolute if parent is None else name,
                        src_dir_fd=parent,
                        dst_dir_fd=parent,
                        follow_symlinks=False,
                    )
                else:
                    if hashlib.sha256(self.read(path)).hexdigest() != expected:
                        reject(
                            "file_conflict",
                            "File changed; read it again before editing.",
                            recoverable=True,
                        )
                    os.replace(
                        temporary if parent is None else temp,
                        absolute if parent is None else name,
                        src_dir_fd=parent,
                        dst_dir_fd=parent,
                    )
                if parent is not None:
                    os.fsync(parent)
            finally:
                try:
                    os.unlink(temporary if parent is None else temp, dir_fd=parent)
                except FileNotFoundError:
                    pass
        try:
            verified = self.read(path) == data
        except ArogoError as exc:
            exc.no_effect = False
            exc.recoverable = False
            raise
        if not verified:
            raise ArogoError(
                "file_verification", "Written file did not verify; inspect before retrying."
            )


class FilePath(Model):
    workspace: Identifier
    path: str = Field(min_length=1, max_length=512)

    @field_validator("path")
    @classmethod
    def safe_path(cls, value):
        parts(value)
        return value


class ListFiles(FilePath):
    path: str = Field(
        default=".",
        min_length=1,
        max_length=512,
        description="Relative directory; . is the workspace root.",
    )
    offset: int = Field(default=0, ge=0, le=2000)
    limit: int = Field(default=10, ge=1, le=30)


class ReadFile(FilePath):
    offset: int = Field(default=0, ge=0, le=MAX_FILE)
    limit: int = Field(default=1500, ge=1, le=16_384)


class CreateFile(FilePath):
    content: str = Field(max_length=65_536)


class EditFile(FilePath):
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    old: str = Field(min_length=1, max_length=16_384)
    new: str = Field(max_length=16_384)


class SearchFiles(ListFiles):
    query: str = Field(min_length=1, max_length=80)
    contents: bool = True


class FileEntry(Model):
    name: str = Field(max_length=512)
    directory: bool
    bytes: int = Field(ge=0)


class FileListing(Model):
    entries: list[FileEntry] = Field(max_length=30)
    next_offset: int | None


class FileContents(Model):
    path: str = Field(max_length=512)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    size: int = Field(ge=0, le=MAX_FILE)
    text: str = Field(max_length=16_384)
    next_offset: int | None


class FileWritten(Model):
    path: str = Field(max_length=512)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    verified: bool


class FileMatch(Model):
    path: str = Field(max_length=512)
    excerpt: str | None = Field(max_length=160)


class FileMatches(Model):
    matches: list[FileMatch] = Field(max_length=30)
    next_offset: int | None


def workspace(args, context):
    return Workspace(context.resources[args.workspace])


def text(data):
    try:
        decoded = data.decode("utf-8")
        if "\x00" in decoded:
            raise ValueError("Binary content")
        return decoded
    except (UnicodeError, ValueError):
        reject("file_encoding", "Read and edit support UTF-8 text, not binary files.")


async def list_files(args, context):
    entries = workspace(args, context).entries(args.path)
    items = [
        {"name": name, "directory": directory, "bytes": size} for name, directory, size in entries
    ]
    page = items[args.offset : args.offset + args.limit]
    return Result(
        data={
            "entries": page,
            "next_offset": args.offset + len(page)
            if len(items) > args.offset + len(page)
            else None,
        }
    )


async def read_file(args, context):
    raw = workspace(args, context).read(args.path)
    decoded = text(raw)
    page = decoded[args.offset : args.offset + args.limit]
    return Result(
        data={
            "path": args.path,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "size": len(raw),
            "text": page,
            "next_offset": args.offset + len(page)
            if args.offset + len(page) < len(decoded)
            else None,
        }
    )


async def create_file(args, context):
    try:
        root = workspace(args, context)
        root.makedirs(args.path)
        root.write(args.path, args.content.encode())
        return Result(
            data={
                "path": args.path,
                "sha256": hashlib.sha256(args.content.encode()).hexdigest(),
                "verified": True,
            }
        )
    except FileExistsError:
        reject(
            "file_conflict",
            "File exists; read it and use a digest-guarded edit.",
            recoverable=True,
        )


async def edit_file(args, context):
    root = workspace(args, context)
    original = root.read(args.path)
    if hashlib.sha256(original).hexdigest() != args.sha256:
        reject("file_conflict", "File changed; read it again before editing.", recoverable=True)
    value = text(original)
    # Models rarely reproduce \r. In a file using CRLF throughout, LF-only old/new text
    # matches its LF form and the result keeps CRLF. Mixed files require an exact match.
    crlf = (
        "\r\n" in value
        and value.count("\r\n") == value.count("\n")
        and "\r" not in args.old + args.new
    )
    if crlf:
        value = value.replace("\r\n", "\n")
    if value.count(args.old) != 1:
        reject(
            "file_conflict",
            "The old text must match exactly once; read the file again.",
            recoverable=True,
        )
    value = value.replace(args.old, args.new, 1)
    updated = (value.replace("\n", "\r\n") if crlf else value).encode()
    root.write(args.path, updated, args.sha256)
    return Result(
        data={"path": args.path, "sha256": hashlib.sha256(updated).hexdigest(), "verified": True}
    )


async def search_files(args, context):
    root = workspace(args, context)
    pending = [args.path]
    found = []
    scanned = total = 0
    deadline = time.monotonic() + 1
    while pending:
        directory = pending.pop()
        for name, is_directory, size in root.entries(directory):
            scanned += 1
            if scanned > 2000 or time.monotonic() > deadline:
                reject(
                    "search_limit", "Search reached its scan limit; choose a narrower directory."
                )
            path = str(PurePosixPath(directory) / name)
            if is_directory:
                pending.append(path)
                continue
            match = args.query.casefold() in name.casefold()
            snippet = None
            if args.contents and size <= MAX_FILE:
                total += size
                if total > 4 * 1024 * 1024:
                    reject("search_limit", "Search reached 4 MiB; choose a narrower directory.")
                try:
                    value = text(root.read(path))
                except ArogoError as exc:
                    if exc.code != "file_encoding":
                        raise
                    continue
                position = value.casefold().find(args.query.casefold())
                if position >= 0:
                    match = True
                    snippet = value[max(0, position - 30) : position + 130]
            if match:
                found.append({"path": path, "excerpt": snippet})
    found.sort(key=lambda item: item["path"])
    page = found[args.offset : args.offset + args.limit]
    return Result(
        data={
            "matches": page,
            "next_offset": args.offset + len(page)
            if len(found) > args.offset + len(page)
            else None,
        }
    )


def file_tools():
    outputs = {
        "file_list": FileListing,
        "file_search": FileMatches,
        "file_read": FileContents,
        "file_create": FileWritten,
        "file_edit": FileWritten,
    }
    entries = (
        ("file_list", "List one directory, with pagination.", ListFiles, list_files, "read"),
        (
            "file_search",
            "Search filenames and UTF-8 contents literally; narrow path for large trees.",
            SearchFiles,
            search_files,
            "read",
        ),
        (
            "file_read",
            "Read UTF-8 text. offset/limit count characters; paginate to read a complete file.",
            ReadFile,
            read_file,
            "read",
        ),
        (
            "file_create",
            "Create a new UTF-8 file and any missing folders, refusing overwrite, and verify it.",
            CreateFile,
            create_file,
            "local_write",
        ),
        (
            "file_edit",
            "Replace one exact text match using the sha256 returned by a read or create. "
            "Never invent a digest. Verifies the result.",
            EditFile,
            edit_file,
            "local_write",
        ),
    )
    return tuple(
        Tool(
            name,
            description,
            "filesystem:" + risk,
            schema,
            Result[outputs[name]],
            handler,
            risk=risk,
            idempotent=risk == "read",
            # Version 2 of file_create also creates missing parent directories.
            version="2" if name == "file_create" else "1",
            resource_kind="workspace",
            resource_field="workspace",
            contextual=True,
            cancellation="bounded synchronous operation; cancellation between operations",
        )
        for name, description, schema, handler, risk in entries
    )
