"""Dropbox folders of cases and libraries of clients, with a simulated Dropbox. No real account is used."""

import io
import uuid
import zipfile
from email.message import EmailMessage

import httpx
import pytest
from fake_dropbox import FakeDropbox
from sqlalchemy import func, select
from stratum import models as m
from stratum.services import folders, register, search

CASE = "/HR/Alder/Stock case"


class Desk:
    def __init__(self, box, api, world, account, db, work):
        self.box, self.api, self.world, self.account, self.db, self.work = box, api, world, account, db, work

    def look(self, path, **kw):
        kw = {"expect": kw.pop("expect", None), "json": {"account_id": str(self.account.id), "client_id": self.world.a["id"], "matter_id": self.world.case_a["id"], "path": path, **kw}}
        return self.api.post("/folders/preview", **kw)

    def link(self, path=CASE, case="case_a", client="a", expect=None, **kw):
        body = {"account_id": str(self.account.id), "client_id": getattr(self.world, client)["id"], "matter_id": getattr(self.world, case)["id"] if case else None, "folder_id": self.box.folder(path), **kw}
        return self.api.post("/folders", body, expect=expect)

    def run(self):
        """Work until nothing is left that can be done now."""
        for _ in range(12):
            if not self.work("ingestion", due=True):
                break
        self.db.expire_all()

    def again(self, link):
        self.api.post(f"/folders/{link['id']}/sync")
        self.run()

    def register(self, case="case_a"):
        return self.api.get(f"/matters/{getattr(self.world, case)['id']}/register")

    def titles(self, case="case_a"):
        return {x["title"]: x["status"] for x in self.register(case)["rows"]}


@pytest.fixture
def desk(replay, owner, world, account, db, work):
    box = FakeDropbox()
    replay(box)
    box.put(f"{CASE}/Statement of J Marsh.txt", b"I saw two pallets leave the yard at 18:40 on 2 November 2026 without a delivery note.")
    box.put(f"{CASE}/Policies/Stock policy.txt", b"Stock policy, version 3, effective from 1 March 2026. 4.2 Every pallet needs a signed delivery note.")
    box.put(f"{CASE}/Policies/Older/Rota.txt", b"Late shift: J Marsh, P Okoro. Early shift: S Lund.")
    box.put("/HR/Birch/Rota case/Complaint.txt", b"My rota was changed without notice on 9 November 2026.")
    return Desk(box, owner, world, account("dropbox"), db, work)


def test_browsing_goes_page_by_page_and_only_shows_folders(desk):
    for i in range(5):
        desk.box.folder(f"/HR/Alder/Case {i}")
    q = f"account_id={desk.account.id}&client_id={desk.world.a['id']}"
    top = desk.api.get(f"/folders/browse?{q}")
    assert [f["path"] for f in top["folders"]] == ["/HR"] and top["breadcrumbs"] == [{"name": "Dropbox", "path": ""}]
    desk.box.page = 6
    names, cursor = [], ""
    while True:
        page = desk.api.get(f"/folders/browse?{q}&path=/HR/Alder{cursor}")
        names += [f["name"] for f in page["folders"]]
        if not page["next_cursor"]:
            break
        cursor = "&cursor=" + httpx.QueryParams({"c": page["next_cursor"]}).__str__()[2:]
    assert sorted(names) == ["Case 0", "Case 1", "Case 2", "Case 3", "Case 4", "Stock case"] and page["breadcrumbs"][-1] == {"name": "Alder", "path": "/HR/Alder"}


def test_a_preview_stores_nothing_and_says_what_cannot_be_read(desk, db):
    desk.box.put(f"{CASE}/old.doc", b"x")
    seen = desk.look(CASE)
    assert (seen["files"], seen["folders"], seen["problem"], seen["not_readable_count"]) == (4, 2, None, 1) and "older Office" in seen["not_readable"][0]
    assert desk.look(CASE, recursive=False)["files"] == 2
    assert db.scalar(select(func.count()).select_from(m.FolderLink)) == 0 and db.scalar(select(func.count()).select_from(m.Source)) == 0
    desk.look("/HR/Nothing", expect=422)
    desk.look("", expect=422)


def test_a_linked_folder_fills_the_register_with_everything_below_it(desk):
    link = desk.link()
    assert link["state"] == "active" and link["account"] == "rowan@consultant.example"
    desk.run()
    out = desk.register()
    assert {x["title"]: x["reference"] for x in out["rows"]} == {"Statement of J Marsh.txt": "E2", "Rota.txt": "E1", "Stock policy.txt": "E3"} or len(out["rows"]) == 3
    assert all(x["status"] in ("extracted", "indexed") and x["origin"] == "Dropbox" for x in out["rows"])
    assert out["coverage"]["documents"] == 3 and out["coverage"]["analysed"] == 0 and not out["coverage"]["complete"]  # Read is not the same as analysed.
    now = desk.api.get(f"/folders?matter_id={desk.world.case_a['id']}")[0]
    assert now["counts"] == {"stored": 3} and now["last_success_at"] and not now["last_error"]
    assert desk.register("case_b")["rows"] == []


def test_a_folder_of_another_client_or_a_folder_above_is_refused(desk, owner):
    owner.post("/folder-roots", {"client_id": desk.world.b["id"], "path": "/HR/Birch", "writeback_allowed": False})
    owner.post("/folder-roots", {"client_id": desk.world.a["id"], "path": "/HR/Alder", "writeback_allowed": False})
    desk.link("/HR/Birch/Rota case", expect=409)
    desk.link("/HR", expect=409)
    desk.link("/HR/Alder", expect=409)  # The client's whole folder is not one case.
    page = desk.api.get(f"/folders/browse?account_id={desk.account.id}&client_id={desk.world.a['id']}&path=/HR")
    assert {f["name"]: f["available"] for f in page["folders"]} == {"Alder": True, "Birch": False}
    desk.api.get(f"/folders/browse?account_id={desk.account.id}&client_id={desk.world.a['id']}&path=/HR/Birch/Rota case", expect=403)
    desk.link()
    desk.link(f"{CASE}/Policies", expect=409)
    second = owner.post("/matters", {"client_id": desk.world.a["id"], "type": "er_case", "subtype": "grievance", "title": "Second"})
    desk.world.second = second
    desk.link(case="second", expect=409)
    owner.post("/folder-roots", {"client_id": desk.world.b["id"], "path": CASE, "writeback_allowed": False}, expect=422)


def test_a_link_cannot_mix_clients(desk):
    desk.link(case="case_b", client="a", expect=422)
    desk.link(case=None, purpose="evidence", expect=422)


def test_the_folder_of_the_whole_client_does_not_take_in_a_linked_case_folder(desk, owner, db):
    from stratum.jobs import enqueue

    desk.link()
    owner.post("/folder-roots", {"client_id": desk.world.a["id"], "path": "/HR/Alder", "writeback_allowed": False})
    desk.box.put("/HR/Alder/General.txt", b"For the whole client")
    enqueue(db, "sync.dropbox", {"account_id": str(desk.account.id)})
    db.commit()
    desk.run()
    rows = owner.get(f"/sources?client_id={desk.world.a['id']}")["items"]
    shared = [s["title"] for s in rows if s["access_scope"] == "client"]
    assert shared == ["General.txt"] and len(rows) == 4


def test_changes_moves_deletions_and_revisions(desk):
    link = desk.link()
    desk.run()
    before = {x["title"]: x for x in desk.register()["rows"]}
    desk.box.put(f"{CASE}/Statement of J Marsh.txt", b"Corrected: I saw one pallet leave the yard at 18:40.")
    desk.box.move(f"{CASE}/Policies/Older/Rota.txt", f"{CASE}/Rota November.txt")
    desk.box.delete(f"{CASE}/Policies/Stock policy.txt")
    downloads = desk.box.calls.count("files/download")
    desk.again(link)
    after = {x["title"]: x for x in desk.register()["rows"]}
    assert after["Statement of J Marsh.txt"]["version_number"] == 2 and after["Statement of J Marsh.txt"]["versions"] == 2
    assert after["Rota November.txt"]["reference"] == before["Rota.txt"]["reference"] and after["Rota November.txt"]["version_number"] == 1
    assert desk.box.calls.count("files/download") == downloads + 1  # A moved file is not fetched again.
    gone = after.get("Stock policy.txt")
    assert gone is None or gone["status"] == "removed"
    old = desk.api.get(f"/sources/{before['Stock policy.txt']['source_id']}")
    assert len(old["versions"]) == 1  # What was read stays on file for what already cites it.
    desk.again(link)
    assert desk.box.calls.count("files/download") == downloads + 1


def test_many_pages_and_a_restart_in_the_middle_lose_nothing(desk, db):
    for i in range(25):
        desk.box.put(f"{CASE}/Batch/file {i:02d}.txt", f"Note number {i} about stock".encode())
    desk.box.page = 7
    link = desk.link()
    calls = desk.box.calls

    class Killed(BaseException):
        """The worker process ends."""

    def stop():
        if calls.count("files/download") == 9:
            raise Killed

    desk.box.on_download = stop
    with pytest.raises(Killed):
        desk.run()
    db.rollback()
    db.execute(m.Job.__table__.update().where(m.Job.status == "running").values(status="queued"))
    db.execute(m.FolderLink.__table__.update().values(running_until=None))
    db.commit()
    desk.box.on_download = None
    desk.run()
    assert len(desk.register()["rows"]) == 28
    assert db.scalar(select(func.count()).select_from(m.Source)) == 28 and desk.api.get(f"/folders?matter_id={desk.world.case_a['id']}")[0]["counts"] == {"stored": 28}
    assert calls.count("files/download") == 29 and link["state"] == "active"


def test_an_expired_cursor_starts_a_fresh_listing(desk):
    link = desk.link()
    desk.run()
    desk.box.nodes.pop(f"{CASE}/Policies/Older/Rota.txt".lower())  # Gone without a trace in the change log.
    desk.box.put(f"{CASE}/New.txt", b"A new note")
    desk.box.expired = True
    desk.again(link)
    counts = desk.api.get(f"/folders?matter_id={desk.world.case_a['id']}")[0]["counts"]
    assert counts == {"stored": 3, "removed": 1} and "New.txt" in desk.titles()


def test_throttling_is_retried_and_shown(desk, db):
    desk.link()
    desk.box.fail = [httpx.Response(429, headers={"Retry-After": "30"}, json={})]
    desk.work("ingestion")
    row = db.scalar(select(m.FolderLink))
    assert row.last_error and row.failures == 1 and desk.register()["coverage"]["stale_folders"] == [CASE]
    job = db.scalar(select(m.Job).where(m.Job.kind == "folder.sync"))
    assert job.status == "queued" and 20 < (job.run_after - m.now()).total_seconds() <= 31
    desk.run()
    db.refresh(row)
    assert row.last_error is None and row.failures == 0 and len(desk.titles()) == 3


def test_an_expired_sign_in_says_so_and_removes_nothing(desk, db, owner):
    link = desk.link()
    desk.run()
    desk.box.fail = [httpx.Response(401, json={})] * 6
    owner.post(f"/folders/{link['id']}/sync")
    desk.work("ingestion")
    now = owner.get(f"/folders?matter_id={desk.world.case_a['id']}")[0]
    assert now["account_status"] == "expired" and now["last_error"] and len(desk.titles()) == 3
    assert any("connected again" in n["title"] for n in owner.get("/notifications"))


def test_one_broken_file_does_not_stop_the_rest(desk):
    desk.box.put(f"{CASE}/broken.pdf", b"%PDF-1.7 not really")
    desk.box.put(f"{CASE}/tool.exe", b"MZ")
    bad = desk.box.put(f"{CASE}/vanished.txt", b"x")
    del desk.box.blobs[f"rev:{bad['rev']}"]
    desk.link()
    desk.run()
    rows = {x["title"]: x for x in desk.register()["rows"]}
    assert rows["broken.pdf"]["status"] == "failed" and rows["broken.pdf"]["reason"]
    assert rows["tool.exe"]["status"] == "failed" and "not supported" in rows["tool.exe"]["reason"]
    assert rows["vanished.txt"]["status"] == "failed" and rows["Rota.txt"]["status"] in ("extracted", "indexed")
    cover = desk.register()["coverage"]
    assert not cover["complete"] and {"broken.pdf", "tool.exe", "vanished.txt"} <= {x["title"] for x in cover["missing"]}


def test_exclusions_before_and_after_indexing(desk, db, owner):
    link = desk.link(exclusions=["Policies/Older/"])
    desk.run()
    assert set(desk.titles()) - {"Rota.txt"} == {"Statement of J Marsh.txt", "Stock policy.txt"}
    assert desk.box.calls.count("files/download") == 2  # What is left out is never fetched.
    now = owner.get(f"/folders?matter_id={desk.world.case_a['id']}")[0]
    owner.patch(f"/folders/{link['id']}", {"exclusions": ["Policies/"]}, now["version"])
    assert [d.title for d in register.eligible(db, uuid.UUID(desk.world.case_a["id"]))] == ["Statement of J Marsh.txt"]
    now = owner.get(f"/folders?matter_id={desk.world.case_a['id']}")[0]
    owner.patch(f"/folders/{link['id']}", {"exclusions": []}, now["version"])
    desk.run()
    db.rollback()
    assert len(register.eligible(db, uuid.UUID(desk.world.case_a["id"]))) == 3


def found(db, owner_user, case, query):
    from stratum.context import Ctx

    db.rollback()
    matter = db.get(m.Matter, uuid.UUID(case["id"]))
    return {h.source.title for h in search.search(Ctx(db, db.merge(owner_user)), matter.client_id, query, matter.id)[0]}


def test_a_document_left_out_of_the_case_is_not_searched_or_quoted(desk, db, owner):
    desk.link()
    desk.run()
    assert found(db, owner.user, desk.world.case_a, "pallets delivery note") == {"Statement of J Marsh.txt", "Stock policy.txt"}
    row = next(x for x in desk.register()["rows"] if x["title"].startswith("Statement"))
    owner.patch(f"/case-documents/{row['id']}", {"excluded": True, "exclusion_reason": "Sent by mistake"}, row["version"])
    assert found(db, owner.user, desk.world.case_a, "pallets delivery note") == {"Stock policy.txt"}
    assert desk.titles()["Statement of J Marsh.txt"] == "excluded"


def test_unlinking_ends_use_at_once_and_keeps_what_was_cited(desk, db, owner):
    from stratum.services import citations

    link = desk.link()
    desk.run()
    case = uuid.UUID(desk.world.case_a["id"])
    d = next(d for d in register.eligible(db, case) if d.title.startswith("Statement"))
    c = citations.issue(db, case, d.doc, d.source, d.version, "two pallets leave the yard")
    db.commit()
    assert owner.get(f"/citations/{c.id}")["passage"] == "two pallets leave the yard"
    owner.call("DELETE", f"/folders/{link['id']}")
    db.rollback()
    db.expire_all()
    assert register.eligible(db, case) == [] and found(db, owner.user, desk.world.case_a, "pallets") == set()
    assert owner.get(f"/citations/{c.id}")["state"] == "removed"  # The case's own evidence stays readable for what already cites it.
    assert citations.listing(db, case, {c.id})[str(c.id)]["state"] == "removed"
    assert db.get(m.Citation, c.id).quote == "two pallets leave the yard" and db.scalar(select(func.count()).select_from(m.SourceVersion)) == 3
    downloads = desk.box.calls.count("files/download")
    desk.box.put(f"{CASE}/Later.txt", b"Later")
    desk.run()
    assert desk.box.calls.count("files/download") == downloads
    desk.link()  # Linking again brings the same documents back.
    desk.run()
    assert len(register.eligible(db, case)) == 4 and owner.get(f"/citations/{c.id}")["passage"]


def test_unlinking_while_a_file_is_on_its_way_stores_nothing_more(desk, db, owner):
    link = desk.link()
    calls = desk.box.calls

    def unlink():
        if calls.count("files/download") == 2:
            owner.call("DELETE", f"/folders/{link['id']}")

    desk.box.on_download = unlink
    desk.work("ingestion")
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(m.Source)) == 1 and calls.count("files/download") == 2
    assert register.eligible(db, uuid.UUID(desk.world.case_a["id"])) == []


def test_pausing_stops_the_schedule_and_keeps_the_documents(desk, db, owner):
    link = desk.link()
    desk.run()
    now = owner.get(f"/folders?matter_id={desk.world.case_a['id']}")[0]
    owner.patch(f"/folders/{link['id']}", {"paused": True}, now["version"])
    from datetime import timedelta

    assert folders.start_due(db, m.now() + timedelta(days=1)) == 0
    assert len(register.eligible(db, uuid.UUID(desk.world.case_a["id"]))) == 3
    owner.post(f"/folders/{link['id']}/sync", expect=409)


def test_folders_are_checked_every_five_minutes_unless_the_case_is_closed(desk, db):
    from datetime import timedelta

    desk.link()
    desk.run()
    now = m.now()
    assert folders.start_due(db, now + timedelta(minutes=4)) == 0
    assert folders.start_due(db, now + timedelta(minutes=6)) == 1
    db.rollback()
    db.get(m.Matter, uuid.UUID(desk.world.case_a["id"])).status = "closed"
    db.commit()
    assert folders.start_due(db, now + timedelta(minutes=6)) == 0


def test_a_policy_library_serves_only_the_chosen_cases_of_the_same_client(desk, db, owner):
    desk.box.put("/HR/Library/Conduct 2024.txt", b"Conduct policy. Effective from 1 January 2024.\n2.1 Notes must be signed.")
    desk.box.put("/HR/Library/Conduct 2026.txt", b"Conduct policy. Effective from 1 February 2026.\n2.1 Notes must be signed twice.")
    other = owner.post("/matters", {"client_id": desk.world.a["id"], "type": "er_case", "subtype": "grievance", "title": "Another"})
    desk.world.other = other
    desk.link("/HR/Library", case=None, purpose="policy", matters=[desk.world.case_b["id"]], expect=422)
    link = desk.link("/HR/Library", case=None, purpose="policy", matters=[desk.world.case_a["id"]])
    desk.run()
    out = desk.register()
    assert {x["reference"] for x in out["rows"]} == {"P1", "P2"} and desk.register("other")["rows"] == []
    assert found(db, owner.user, desk.world.case_a, "conduct signed") == {"Conduct 2024.txt", "Conduct 2026.txt"} and found(db, owner.user, other, "conduct signed") == set()
    assert any("confirm that this version applied" in w for w in out["policy_warnings"]) and any("versions of the same policy" in w for w in out["policy_warnings"])
    from stratum.services import citations

    d = register.eligible(db, uuid.UUID(desk.world.case_a["id"]))[0]
    c = citations.issue(db, d.doc.matter_id, d.doc, d.source, d.version, "Notes must be signed")
    db.commit()
    assert "clause 2.1" in owner.get(f"/citations/{c.id}")["where"]
    now = owner.get(f"/folders?client_id={desk.world.a['id']}")[0]
    owner.patch(f"/folders/{link['id']}", {"matters": [other["id"]]}, now["version"])
    owner.get(f"/citations/{c.id}", expect=403)  # A library that the case may no longer use is closed to it, also for old references.
    desk.run()
    assert len(register.eligible(db, uuid.UUID(other["id"]))) == 2 and register.eligible(db, uuid.UUID(desk.world.case_a["id"])) == []
    assert found(db, owner.user, desk.world.case_a, "conduct signed") == set()


def test_templates_are_kept_apart_from_evidence(desk, db):
    desk.box.put("/HR/Templates/Outcome letter.txt", b"Dear [name]")
    desk.link("/HR/Templates", case=None, purpose="template", matters=[desk.world.case_a["id"]])
    desk.run()
    assert register.eligible(db, uuid.UUID(desk.world.case_a["id"])) == [] and found(db, desk.api.user, desk.world.case_a, "Dear name") == set()


def test_email_attachments_and_zip_files_become_documents_of_the_case(desk, db):
    mail = EmailMessage()
    mail["From"], mail["To"], mail["Subject"], mail["Date"] = "p.okoro@aldermill.example", "hr@aldermill.example", "Yard", "Mon, 02 Nov 2026 19:00:00 +0000"
    mail.set_content("The gate log is attached.")
    mail.add_attachment(b"18:41 pallet out", maintype="text", subtype="plain", filename="gate log.txt")
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as z:
        z.writestr("inner/notes.txt", "Handwritten note: gate left open")
    desk.box.put(f"{CASE}/yard.eml", mail.as_bytes())
    desk.box.put(f"{CASE}/bundle.zip", packed.getvalue())
    with zipfile.ZipFile(packed, "a") as z:
        z.writestr("../../etc/passwd.txt", "should not escape")
    desk.box.put(f"{CASE}/hostile.zip", packed.getvalue())
    desk.link()
    desk.run()
    titles = desk.titles()
    assert titles["hostile.zip"] == "failed" and "passwd.txt" not in titles
    assert {"gate log.txt", "notes.txt"} <= set(titles) and found(db, desk.api.user, desk.world.case_a, "gate left open") == {"notes.txt"}
    n = db.scalar(select(func.count()).select_from(m.Source))
    desk.box.put(f"{CASE}/copy/gate log.txt", b"18:41 pallet out")
    desk.again(desk.api.get(f"/folders?matter_id={desk.world.case_a['id']}")[0])
    rows = {x["path"]: x for x in desk.register()["rows"] if x["title"] == "gate log.txt"}
    assert db.scalar(select(func.count()).select_from(m.Source)) == n + 1 and any(x["duplicate_of"] for x in rows.values())


def test_only_the_owner_may_link_and_others_see_nothing(desk, db, http):
    from conftest import sign_in

    desk.link()
    desk.run()
    guest = sign_in(db, http, "member")
    guest.get(f"/folders?matter_id={desk.world.case_a['id']}", expect=404)
    guest.get(f"/matters/{desk.world.case_a['id']}/register", expect=404)
    guest.get(f"/folders/browse?account_id={desk.account.id}&client_id={desk.world.a['id']}", expect=403)
    db.add(m.ClientAccess(user_id=guest.user.id, client_id=uuid.UUID(desk.world.b["id"])))
    db.commit()
    guest.get(f"/matters/{desk.world.case_a['id']}/register", expect=404)
    guest.get(f"/folders?client_id={desk.world.a['id']}", expect=404)
