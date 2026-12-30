"""A small Dropbox that keeps folders, revisions and a change log, so that paging, cursors and restarts can be tested. It is not Dropbox."""

from __future__ import annotations

import json
from typing import Any

import httpx


class FakeDropbox:
    def __init__(self, page: int = 500):
        self.page, self.n = page, 0
        self.nodes: dict[str, dict[str, Any]] = {}
        self.blobs: dict[str, bytes] = {}
        self.log: list[dict[str, Any]] = []
        self.calls: list[str] = []
        self.fail: list[httpx.Response] = []  # Replies to give first, whatever is asked.
        self.expired = False
        self.on_download: Any = None

    def _id(self) -> str:
        self.n += 1
        return f"{self.n:04d}"

    def folder(self, path: str) -> str:
        at = ""
        for part in path.strip("/").split("/"):
            at += "/" + part
            if at.lower() not in self.nodes:
                node = {".tag": "folder", "id": f"id:f{self._id()}", "name": part, "path_display": at, "path_lower": at.lower()}
                self.nodes[at.lower()] = node
                self.log.append(node)
        return self.nodes[path.lower()]["id"]

    def put(self, path: str, data: bytes, id_: str | None = None, **extra: Any) -> dict[str, Any]:
        self.folder(path.rsplit("/", 1)[0])
        old = self.nodes.get(path.lower())
        rev = f"r{self._id()}"
        node = {".tag": "file", "id": id_ or (old or {}).get("id") or f"id:x{self._id()}", "name": path.rsplit("/", 1)[-1], "path_display": path, "path_lower": path.lower(), "rev": rev, "size": len(data), "is_downloadable": True, "server_modified": "2026-11-02T10:00:00Z", **extra}
        self.nodes[path.lower()], self.blobs[f"rev:{rev}"] = node, data
        self.log.append(node)
        return node

    def delete(self, path: str) -> None:
        for key in [k for k in self.nodes if k == path.lower() or k.startswith(path.lower() + "/")]:
            del self.nodes[key]
        self.log.append({".tag": "deleted", "name": path.rsplit("/", 1)[-1], "path_display": path, "path_lower": path.lower()})

    def move(self, a: str, b: str) -> None:
        """As Dropbox reports it: a deletion, and the same file with the same ID and revision somewhere else."""
        node = self.nodes[a.lower()]
        self.delete(a)
        self.folder(b.rsplit("/", 1)[0])
        new = {**node, "name": b.rsplit("/", 1)[-1], "path_display": b, "path_lower": b.lower()}
        self.nodes[b.lower()] = new
        self.log.append(new)

    def _root(self, path: str) -> str:
        return next((n["path_lower"] for n in self.nodes.values() if n["id"] == path), path.lower())

    def _inside(self, node: dict[str, Any], root: str, recursive: bool) -> bool:
        p = node["path_lower"]
        return (p == root and recursive) or (p.startswith(root + "/") and (recursive or "/" not in p[len(root) + 1 :]))

    def _reply(self, kind: str, root: str, recursive: bool, at: int) -> httpx.Response:
        rows = list(self.nodes.values()) if kind == "all" else self.log
        found = [n for n in rows[at : at + self.page] if self._inside(n, root, recursive)]
        end = min(at + self.page, len(rows))
        more = end < len(rows)
        cursor = json.dumps([kind, root, recursive, end] if more or kind == "log" else ["log", root, recursive, len(self.log)])
        return httpx.Response(200, json={"entries": found, "cursor": cursor, "has_more": more})

    def __call__(self, r: httpx.Request) -> httpx.Response:
        name = r.url.path.split("/2/")[-1]
        self.calls.append(name)
        if self.fail:
            return self.fail.pop(0)
        if name == "users/get_current_account":
            return httpx.Response(200, json={"account_id": "a", "root_info": {"root_namespace_id": "1", "home_namespace_id": "1"}})
        if name == "files/download":
            if self.on_download:
                self.on_download()
            data = self.blobs.get(json.loads(r.headers["Dropbox-API-Arg"])["path"])
            return httpx.Response(200, content=data) if data is not None else httpx.Response(409, json={"error_summary": "path/not_found/"})
        body = json.loads(r.content)
        if name == "files/get_metadata":
            node = next((n for n in self.nodes.values() if n["id"] == body["path"] or n["path_lower"] == body["path"].lower()), None)
            return httpx.Response(200, json=node) if node else httpx.Response(409, json={"error_summary": "path/not_found/"})
        if name == "files/list_folder":
            return self._reply("all", self._root(body["path"]), body["recursive"], 0)
        if name == "files/list_folder/continue":
            if self.expired:
                self.expired = False
                return httpx.Response(409, json={"error_summary": "reset/"})
            return self._reply(*json.loads(body["cursor"]))
        raise AssertionError(name)
