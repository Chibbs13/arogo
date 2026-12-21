"""Authenticated host resource declarations; agents can reference only their IDs."""

import ctypes
import hashlib
import json
import os
import sys
from pathlib import Path

from pydantic import Field

from .errors import ArogoError, reject
from .filesystem import identity, linked, validate_root
from .models import ApprovalTrue, Identifier, Model


class WorkspaceApproval(Model):
    id: Identifier
    path: str = Field(min_length=1, max_length=1024)
    read_only: bool = True
    expected_digest: str | None = None
    approve: ApprovalTrue


def save_resource(store, resource_id, kind, config, expected_digest=None):
    encoded = json.dumps(config, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256((kind + "\n" + encoded).encode()).hexdigest()
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT digest FROM tool_resources WHERE id=?", (resource_id,)).fetchone()
        if (old[0] if old else None) != expected_digest:
            raise ArogoError(
                "resource_changed", "Resource changed; review its current configuration.", 409
            )
        db.execute(
            "INSERT INTO tool_resources VALUES(?,?,?,?,1) ON CONFLICT(id) "
            "DO UPDATE SET kind=excluded.kind,config=excluded.config,"
            "digest=excluded.digest,active=1",
            (resource_id, kind, encoded, digest),
        )
        db.execute(
            "INSERT INTO spending_decisions(kind,decision) VALUES('resource_approval',?)",
            (json.dumps({"id": resource_id, "kind": kind, "digest": digest, "config": config}),),
        )
    return store.resource(resource_id)


def approve_workspace(store, approval):
    path = Path(approval.path)
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        reject(
            "workspace_configuration", "Choose an absolute local directory, not a network share."
        )
    try:
        validate_root(path)
        if linked(os.stat(path, follow_symlinks=False)) or not path.is_dir():
            reject("workspace_configuration", "Workspace must be an existing real directory.")
        path = path.resolve(strict=True)
        validate_root(path)
    except ArogoError as exc:
        if exc.code != "path_denied":
            raise
        raise ArogoError(
            "workspace_configuration",
            "Choose a separate workspace; protected or ambiguous directories cannot be approved.",
            no_effect=True,
        ) from exc
    except OSError as exc:
        raise ArogoError(
            "workspace_configuration",
            "Workspace is missing or inaccessible; choose an existing local directory.",
            no_effect=True,
        ) from exc
    if os.name == "nt":
        drive_type = ctypes.WinDLL("kernel32", use_last_error=True).GetDriveTypeW
        drive_type.argtypes = [ctypes.c_wchar_p]
        drive_type.restype = ctypes.c_uint
        if drive_type(path.anchor) not in {2, 3, 6}:
            reject("workspace_configuration", "Network and unknown drives cannot be approved.")
    protected = (
        Path(__file__).parent.resolve(),
        store.path.resolve(),
        Path(sys.prefix).resolve(),
        Path(sys.base_prefix).resolve(),
    )
    if any(path == item or path in item.parents or item in path.parents for item in protected):
        reject(
            "workspace_configuration",
            "Use a separate workspace, outside Arogo's code, Python installations "
            "and application database.",
        )
    config = {"path": str(path), "identity": identity(path), "read_only": approval.read_only}
    return save_resource(store, approval.id, "workspace", config, approval.expected_digest)


def revoke_resource(store, resource_id):
    with store.connect() as db:
        db.execute("UPDATE tool_resources SET active=0 WHERE id=?", (resource_id,))
