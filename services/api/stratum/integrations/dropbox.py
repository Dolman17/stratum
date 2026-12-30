"""Dropbox, limited to approved client folders. Reading and writing are separate permissions."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .base import Api, Conflict, CursorExpired, OAuth, ProviderError

RPC = "https://api.dropboxapi.com/2"
CONTENT = "https://content.dropboxapi.com/2"
OAUTH = OAuth(
    "dropbox", "Dropbox", "https://www.dropbox.com/oauth2/authorize", "https://api.dropboxapi.com/oauth2/token",
    {"read": ["account_info.read", "files.metadata.read", "files.content.read"],
     "write": ["account_info.read", "files.metadata.read", "files.content.read", "files.content.write"]},
    {"token_access_type": "offline"},
    {"files_read": "files.content.read", "files_write": "files.content.write"},
)  # fmt: skip


def identity(api: Api) -> str:
    return api.request("POST", f"{RPC}/users/get_current_account").json()["email"].lower()


def changes(api: Api, folder: str, cursor: str | None) -> tuple[list[dict[str, Any]], str]:
    out: list[dict[str, Any]] = []
    if cursor:
        try:
            data = api.post(f"{RPC}/files/list_folder/continue", {"cursor": cursor})
        except Conflict as exc:  # Dropbox reports an expired cursor as 409 "reset".
            raise CursorExpired("Dropbox asked for a fresh folder listing") from exc
    else:
        data = api.post(f"{RPC}/files/list_folder", {"path": folder, "recursive": True, "include_deleted": False, "limit": 500})
    while True:
        out += data["entries"]
        if not data["has_more"]:
            return out, data["cursor"]
        data = api.post(f"{RPC}/files/list_folder/continue", {"cursor": data["cursor"]})


def _arg(value: dict[str, Any]) -> str:
    return json.dumps(value)  # ensure_ascii keeps the header valid


def download(api: Api, rev: str) -> bytes:
    return api.request("POST", f"{CONTENT}/files/download", headers={"Dropbox-API-Arg": _arg({"path": f"rev:{rev}"})}, timeout=300).content


def metadata(api: Api, path: str) -> dict[str, Any] | None:
    try:
        return api.post(f"{RPC}/files/get_metadata", {"path": path})
    except Conflict:
        return None


# --- Folders that a person chose for a case ----------------------------------------------------------------------
def _root(namespace: str | None) -> dict[str, str]:
    """Team folders are only visible from the team's own root. A personal account needs nothing."""
    return {"Dropbox-API-Path-Root": _arg({".tag": "root", "root": namespace})} if namespace else {}


def _rpc(api: Api, name: str, body: dict[str, Any], namespace: str | None) -> dict[str, Any]:
    return api.request("POST", f"{RPC}/files/{name}", json=body, headers=_root(namespace)).json()


def team_space(api: Api) -> str | None:
    info = api.request("POST", f"{RPC}/users/get_current_account").json().get("root_info") or {}
    root, home = info.get("root_namespace_id"), info.get("home_namespace_id")
    return str(root) if root and root != home else None


def folder(api: Api, path: str, namespace: str | None) -> dict[str, Any] | None:
    """A folder by its path or its lasting ID. None when it is not there, or is not a folder."""
    try:
        found = _rpc(api, "get_metadata", {"path": path}, namespace)
    except Conflict:
        return None
    return found if found.get(".tag") == "folder" else None


def page(api: Api, path: str, namespace: str | None, cursor: str | None, recursive: bool, limit: int = 500) -> dict[str, Any]:
    """One page of a listing, or of the changes since a cursor. The caller stores it before it asks for the next."""
    if cursor is None:
        return _rpc(api, "list_folder", {"path": path, "recursive": recursive, "include_deleted": False, "limit": limit}, namespace)
    try:
        return _rpc(api, "list_folder/continue", {"cursor": cursor}, namespace)
    except Conflict as exc:
        raise CursorExpired("Dropbox asked for a fresh folder listing") from exc


def upload(api: Api, path: str, data: bytes, rev: str | None) -> dict[str, Any]:
    """Create a file, or update exactly revision ``rev``. Never overwrites something else."""
    mode: Any = {".tag": "update", "update": rev} if rev else "add"
    headers = {
        "Dropbox-API-Arg": _arg({"path": path, "mode": mode, "autorename": False, "strict_conflict": True, "mute": True}),
        "Content-Type": "application/octet-stream",
    }
    if len(data) > 150 * 1024 * 1024:
        raise ProviderError("Files over 150 MB cannot be published")
    return api.request("POST", f"{CONTENT}/files/upload", headers=headers, content=data, mutating=True, timeout=300).json()


def content_hash(data: bytes) -> str:
    """Dropbox's own hash: SHA-256 over the SHA-256 of each 4 MiB block."""
    size = 4 * 1024 * 1024
    return hashlib.sha256(b"".join(hashlib.sha256(data[i : i + size]).digest() for i in range(0, len(data), size))).hexdigest()

