"""Read-only operator views of approved workspaces, and their sandboxed web preview.

Every read goes through the existing `Workspace` (identity-pinned root, no links,
protected paths denied, 256 KiB per file). Nothing here writes or executes.
"""

import hashlib
import hmac
import json
from pathlib import PurePosixPath

from .errors import ArogoError
from .filesystem import Workspace

TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
}


def workspace(store, resource_id):
    resource = store.resource(resource_id)
    if resource["kind"] != "workspace":
        raise ArogoError("resource_denied", "This resource is not a workspace.", 403)
    return resource, Workspace(resource)


def entries(store, resource_id, path):
    _, root = workspace(store, resource_id)
    return {
        "path": path,
        "entries": [
            {"name": name, "directory": directory, "size": size}
            for name, directory, size in root.entries(path)
        ],
    }


def content(store, resource_id, path):
    _, root = workspace(store, resource_id)
    data = root.read(path)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    return {
        "path": path,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "text": text,
    }


def preview_token(key, resource):
    """Bound to the approval digest and the operator session's preview key."""
    message = f"preview\n{resource['id']}\n{resource['digest']}".encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def preview(store, key, resource_id, token, path, origin):
    try:
        resource, root = workspace(store, resource_id)
    except ArogoError:
        resource = None
    if resource is None or not hmac.compare_digest(token, preview_token(key, resource)):
        raise ArogoError(
            "preview_missing", "This preview has expired; open it again from Arogo.", 404
        )
    path = path or "index.html"
    try:
        data = root.read(path)
    except ArogoError as exc:
        if exc.code == "file_missing":
            raise ArogoError("preview_missing", "No such file in this workspace.", 404) from exc
        raise
    base = f"{origin}/preview/{resource_id}/{token}/"
    # Opaque origin (no allow-same-origin): no cookies, storage or Arogo API access.
    # Loads only from this workspace path; no network at all.
    policy = (
        "sandbox allow-scripts allow-forms allow-modals; default-src 'none'; "
        f"script-src {base} 'unsafe-inline'; style-src {base} 'unsafe-inline'; "
        f"img-src {base} data:; font-src {base}; media-src {base}; connect-src 'none'; "
        f"form-action 'none'; base-uri 'none'; frame-ancestors {origin}"
    )
    kind = TYPES.get(PurePosixPath(path).suffix.lower(), "text/plain; charset=utf-8")
    return data, kind, policy


def executions(store, agent_id, limit=20):
    """This agent's isolated executions, newest first, from their receipts."""
    with store.connect() as db:
        rows = db.execute(
            "SELECT r.run_id, r.call_id, r.status, r.arguments, r.result, r.dispatched_at, "
            "r.finished_at FROM tool_receipts r JOIN runs u ON u.id=r.run_id "
            "WHERE u.agent_id=? AND r.tool='execution_run' ORDER BY r.id DESC LIMIT ?",
            (agent_id, limit),
        ).fetchall()
    result = []
    for row in rows:
        arguments = json.loads(row["arguments"] or "{}")
        try:
            data = json.loads(row["result"] or "")["data"]
        except (ValueError, TypeError, KeyError):
            data = {}
        data = data if isinstance(data, dict) else {}
        result.append(
            {
                "run_id": row["run_id"],
                "call_id": row["call_id"],
                "status": row["status"],
                "workspace": arguments.get("workspace"),
                "kind": arguments.get("kind"),
                "program": arguments.get("program"),
                "execution_id": data.get("execution_id"),
                "outcome": data.get("status"),
                "return_code": data.get("return_code"),
                "output": data.get("output") or (row["result"] if not data else ""),
                "changed_files": data.get("changed_files", []),
                "dispatched_at": row["dispatched_at"],
                "finished_at": row["finished_at"],
            }
        )
    return result
