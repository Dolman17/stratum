"""Dropbox folders and Teams transcripts with replayed replies (gates A05, A08)."""

import json
import uuid

import httpx
import pytest
from sqlalchemy import select, text
from stratum import models as m
from stratum.integrations.dropbox import content_hash
from stratum.jobs import enqueue


class Dropbox:
    def __init__(self):
        self.entries, self.files, self.uploads, self.reset = [], {}, [], False
        self.at_path: dict[str, dict] = {}

    def file(self, id_, path, rev, data):
        self.files[f"rev:{rev}"] = data
        return {".tag": "file", "id": f"id:{id_}", "name": path.rsplit("/", 1)[-1], "path_display": path, "rev": rev, "size": len(data), "is_downloadable": True}

    def __call__(self, r):
        path = r.url.path
        if path.endswith("/list_folder/continue") and self.reset:
            self.reset = False
            return httpx.Response(409, json={"error_summary": "reset/"})
        if "/list_folder" in path:
            return httpx.Response(200, json={"entries": self.entries, "cursor": "c1", "has_more": False})
        arg = json.loads(r.headers.get("Dropbox-API-Arg", "{}"))
        if path.endswith("/download"):
            return httpx.Response(200, content=self.files[arg["path"]])
        if path.endswith("/get_metadata"):
            found = self.at_path.get(json.loads(r.content)["path"])
            return httpx.Response(200, json=found) if found else httpx.Response(409, json={})
        if path.endswith("/upload"):
            here = self.at_path.get(arg["path"])
            if here and (arg["mode"] == "add" or arg["mode"].get("update") != here["rev"]):
                return httpx.Response(409, json={"error_summary": "path/conflict"})
            self.uploads.append(arg)
            self.at_path[arg["path"]] = {"rev": f"r{len(self.uploads)}", "content_hash": content_hash(r.content)}
            return httpx.Response(200, json={"rev": f"r{len(self.uploads)}"})
        raise AssertionError(path)


@pytest.fixture
def box(replay, owner, world, account, db, work):
    d = Dropbox()
    replay(d)
    row = account("dropbox")
    owner.post("/folder-roots", {"client_id": world.a["id"], "path": "/Clients/Alder", "writeback_allowed": True})

    def sync():
        enqueue(db, "sync.dropbox", {"account_id": str(row.id)})
        db.commit()
        work("ingestion")
        return owner.get(f"/sources?client_id={world.a['id']}")["items"]

    d.sync = sync
    return d


def test_revisions_moves_and_deletions(box, owner):
    box.entries = [box.file("1", "/Clients/Alder/policy.txt", "a1", b"one"), box.file("9", "/Clients/Other/x.txt", "z", b"outside")]
    assert [s["title"] for s in box.sync()] == ["policy.txt"]
    box.sync()
    sid = box.sync()[0]["id"]
    assert len(owner.get(f"/sources/{sid}")["versions"]) == 1
    box.entries = [box.file("1", "/Clients/Alder/New/policy.txt", "a2", b"two")]
    after = box.sync()
    assert len(after) == 1 and after[0]["path"] == "/Clients/Alder/New/policy.txt" and len(owner.get(f"/sources/{sid}")["versions"]) == 2
    box.entries = [{".tag": "deleted", "name": "policy.txt", "path_display": "/Clients/Alder/New/policy.txt"}]
    assert box.sync()[0]["state"] == "deleted_at_origin"
    assert len(owner.get(f"/sources/{sid}")["versions"]) == 2  # The preserved copies stay.


def test_expired_cursor_relists_and_marks_missing(box):
    box.entries = [box.file("1", "/Clients/Alder/a.txt", "a1", b"one"), box.file("2", "/Clients/Alder/b.txt", "b1", b"two")]
    box.sync()
    box.reset, box.entries = True, [box.file("1", "/Clients/Alder/a.txt", "a1", b"one")]
    assert {s["title"]: s["state"] for s in box.sync()} == {"a.txt": "active", "b.txt": "missing"}


def test_a_permanently_removed_file_does_not_come_back(box, owner, db):
    box.entries = [box.file("1", "/Clients/Alder/policy.txt", "a1", b"one")]
    box.sync()
    owner.post("/retention-rules", {"category": "document", "days": 1, "basis": "Agreed", "enabled": True})
    db.execute(text("UPDATE sources SET created_at = now() - interval '9 days'"))
    db.commit()
    a = owner.post("/ops/retention/request")
    owner.approve(a)
    owner.post(f"/approvals/{a['id']}/execute")
    box.reset = True  # Dropbox lists everything again.
    assert box.sync() == []
    db.rollback()
    kept = db.scalar(select(m.Source))
    assert kept.state == "purged" and "policy" not in kept.title and kept.path is None


def test_folders_of_two_clients_cannot_overlap(box, owner, world):
    for path in ("/Clients/Alder/Sub", "/Clients", "/", "/Clients/../x"):
        owner.post("/folder-roots", {"client_id": world.b["id"], "path": path}, expect=422)


def final_export(owner, world):
    t = owner.post("/templates", {"name": "Letter", "doc_type": "letter"})
    v = owner.post(f"/templates/{t['id']}/versions", {"content": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Dear {{ name }}"}]}]}})
    v = owner.post(f"/template-versions/{v['id']}/approve", version=v["version"])
    d = owner.post("/documents", {"client_id": world.a["id"], "title": "Letter", "template_version_id": v["id"], "variables": {"name": "Mara"}})["document"]
    d = owner.post(f"/documents/{d['id']}/review", version=d["version"])
    d = owner.post(f"/documents/{d['id']}/approve", version=d["version"])
    return d, owner.post(f"/documents/{d['id']}/exports", {"format": "docx"})


def test_writeback_needs_approval_and_never_overwrites(box, owner, world, work):
    d, e = final_export(owner, world)
    assert e["watermark"] is False
    owner.post(f"/exports/{e['id']}/request-publish", {"path": "/Clients/Birch/x.docx"}, expect=422)
    a = owner.post(f"/exports/{e['id']}/request-publish", {"path": "/Clients/Alder/letter.docx"})
    owner.approve(a)
    owner.post(f"/approvals/{a['id']}/execute")
    work()
    assert len(box.uploads) == 1 and owner.get(f"/documents/{d['id']}")["status"] == "published"
    box.at_path["/Clients/Alder/taken.docx"] = {"rev": "someone-else"}
    a = owner.post(f"/exports/{e['id']}/request-publish", {"path": "/Clients/Alder/taken.docx"})
    owner.approve(a)
    job = owner.post(f"/approvals/{a['id']}/execute")
    work()
    assert owner.get(f"/ops/jobs/{job['job_id']}")["status"] == "dead" and len(box.uploads) == 1


VTT = b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Sam>Hello</v>\n"


def test_teams_import_then_denied_with_manual_route(replay, account, owner, world, work, db):
    row = account("microsoft")
    state = {"denied": False}

    def graph(r):
        if state["denied"]:
            return httpx.Response(403, json={"error": {"code": "Forbidden"}})
        if r.url.path.endswith("/onlineMeetings"):
            return httpx.Response(200, json={"value": [{"id": "M1"}]})
        if r.url.path.endswith("/content"):
            return httpx.Response(200, content=VTT)
        return httpx.Response(200, json={"value": [{"id": "T1"}]})

    replay(graph)

    def meeting(title):
        x = owner.post("/meetings", {"matter_id": world.case_a["id"], "title": title, "starts_at": "2026-03-10T10:00:00Z", "ends_at": "2026-03-10T11:00:00Z", "join_url": f"https://teams.microsoft.com/l/{title}"})
        return x["id"]

    def sync():
        enqueue(db, "sync.teams", {"account_id": str(row.id)})
        db.commit()
        work("ingestion")

    one = meeting("one")
    sync()
    sync()
    assert len(owner.get(f"/meetings/{one}/transcripts")) == 1 and owner.get(f"/meetings/{one}/transcripts")[0]["origin"] == "microsoft"
    state["denied"] = True
    two = meeting("two")
    sync()
    assert owner.get(f"/meetings/{two}")["transcript_state"] == "provider_denied"
    owner.call("POST", f"/meetings/{two}/import-transcript", files={"file": ("t.vtt", VTT)})
    assert owner.get(f"/meetings/{two}/transcripts")[0]["origin"] == "import"
    assert db.query(m.Meeting).filter_by(id=uuid.UUID(two)).count() == 1
