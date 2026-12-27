"""Permanent removal of case records, and finding everything held about one person."""

import json
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Enum,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    Time,
    func,
    insert,
    inspect,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from stratum import models as m
from stratum import storage

TABLES = m.Base.metadata.tables
SHARED = {"clients", "users", "integration_accounts", "legal_sources", "legal_versions", "legal_chunks", "templates", "template_versions", "client_policies", "client_policy_versions", "contacts"}
# Identifiers that stop a later synchronisation from bringing an erased item back, and the record of AI spending.
STAYS = {"sources.external_id", "emails.external_thread_id", "email_messages.external_id", "ai_jobs.task", "ai_runs.provider", "ai_runs.model", "ai_runs.prompt_version", "ai_runs.prompt_hash", "ai_runs.error", "time_entries.origin_ref"}


def case_tables():
    """Every table that holds part of a matter: those with a matter, and whatever cannot exist without them."""
    found = {t.name for t in TABLES.values() if "matter_id" in t.c} | {"matters"}
    while True:
        more = {t.name for t in TABLES.values() for fk in t.foreign_key_constraints for e in fk.elements
                if not e.parent.nullable and e.column.table.name in found and t.name not in SHARED} - found  # fmt: skip
        if not more:
            return found
        found |= more


def fill(db, user_id, client_id, matter_id, mark):
    """One linked row in every table of a case. New tables join in by themselves."""
    ids = {"matters": matter_id, "clients": client_id, "users": user_id}
    wanted = case_tables() - {"matters", "legal_holds"}
    account = db.scalar(select(m.IntegrationAccount.id))
    for t in m.Base.metadata.sorted_tables:
        if t.name not in wanted:
            continue
        row = {}
        links = {e.parent.name: e for fk in t.foreign_key_constraints for e in fk.elements if e.column.name == "id"}
        for c in t.c:
            if c.computed is not None or c.name == "archived_at" or "Vector" in type(c.type).__name__ or c.name == "embedding":
                continue
            if c.name == "id":
                if isinstance(c.type, Integer):
                    continue
                row["id"] = uuid.uuid4()
            elif c.name == "client_id":
                row[c.name] = client_id
            elif c.name == "matter_id":
                row[c.name] = matter_id
            elif c.name == "account_id":
                row[c.name] = account
            elif c.name in links:
                target = links[c.name].column.table.name
                row[c.name] = ids.get(target) if target != t.name else None
            elif c.name == "pointer":
                row[c.name] = storage.put_bytes(mark.encode()).pointer
            elif isinstance(c.type, Enum):
                row[c.name] = {"emails.channel": "gmail", "emails.match_status": "confirmed", "jobs.status": "succeeded", "ai_jobs.status": "completed", "outbound_drafts.status": "sent"}.get(f"{t.name}.{c.name}", c.type.enums[0])
            elif isinstance(c.type, JSONB):
                row[c.name] = {"note": mark} if c.default is None or callable(getattr(c.default, "arg", None)) and isinstance(c.default.arg(None), dict) else [mark]
            elif isinstance(c.type, (String, Text)):
                row[c.name] = f"{mark} {t.name}"[: c.type.length or 200] if c.unique is None else f"{mark}{uuid.uuid4().hex}"[: c.type.length or 200]
            elif isinstance(c.type, Boolean):
                row[c.name] = False
            elif isinstance(c.type, Integer):
                row[c.name] = 1
            elif isinstance(c.type, Numeric):
                row[c.name] = Decimal(1)
            elif isinstance(c.type, DateTime):
                row[c.name] = m.now() + timedelta(hours=1 if c.name.startswith("end") else 0)
            elif isinstance(c.type, Date):
                row[c.name] = m.now().date()
            elif isinstance(c.type, (LargeBinary, Time)):
                row[c.name] = None if c.nullable else b"x"
            elif not c.nullable and "UUID" in str(c.type).upper() + type(c.type).__name__.upper():
                row[c.name] = ids.get("allegations", matter_id)
        if t.name == "sources":
            row["external_id"] = f"{mark}:{uuid.uuid4().hex}"
        ids[t.name] = db.execute(insert(t).values(**row).returning(t.c.id)).scalar_one()
    db.commit()
    return ids


def holds(db, mark):
    """Every table and column, in the whole database, that still contains a mark."""
    found = set()
    for t in TABLES.values():
        for c in t.c:
            if isinstance(c.type, (String, Text, JSONB)) and db.scalar(select(func.count()).select_from(t).where(func.cast(c, Text).contains(mark))):
                found.add(f"{t.name}.{c.name}")
    db.commit()
    return found


def rows_with(db, client_mark):
    """Everything that carries the mark, as comparable text."""
    out = {}
    for name in case_tables():
        t = TABLES[name]
        cols = [c for c in t.c if c.name not in ("updated_at", "version")]
        out[name] = sorted(str(tuple(r)) for r in db.execute(select(*cols)) if client_mark in str(tuple(r)))
    db.commit()
    return out


@pytest.fixture
def gmail(db):
    from stratum.crypto import encrypt_json

    a = m.IntegrationAccount(provider="google", external_account="rowan@consultant.example", token=encrypt_json({}), scopes=[], status="connected")
    db.add(a)
    db.commit()
    return a


def close(owner, mid):
    return owner.post(f"/matters/{mid}/close", {"reason": "Complete", "acknowledge_open": True}, version=owner.get(f"/matters/{mid}")["version"])


def erase(owner, kind, id_):
    a = owner.post("/ops/erase/request", {"kind": kind, "id": str(id_)})
    owner.approve(a)
    owner.post(f"/approvals/{a['id']}/execute")
    return a


def test_erasing_a_closed_matter_leaves_nothing_of_it_anywhere(owner, world, db, gmail):
    other = owner.post("/matters", {"client_id": world.a["id"], "type": "er_case", "subtype": "grievance", "title": "Quillfeather rota"})
    owner.patch(f"/matters/{world.case_a['id']}", {"title": "Zephyrine stock"}, version=world.case_a["version"])
    mine = fill(db, owner.user.id, uuid.UUID(world.a["id"]), uuid.UUID(world.case_a["id"]), "Zephyrine")
    fill(db, owner.user.id, uuid.UUID(world.a["id"]), uuid.UUID(other["id"]), "Quillfeather")
    db.add(m.Report(kind="client_activity", client_id=uuid.UUID(world.a["id"]), period_start=m.now().date(), period_end=m.now().date(), content={"matters_closed": [{"title": "Zephyrine stock"}]}))
    db.add(m.Approval(action="email.send", target_id=str(mine["outbound_drafts"]), summary={"body": "Zephyrine"}, payload_hash="a" * 64, status="used", expires_at=m.now()))
    db.add(m.Notification(user_id=owner.user.id, kind="deadline", title="Zephyrine is due", link=f"/matters/{world.case_a['id']}", dedupe_key="k1"))
    db.commit()
    close(owner, world.case_a["id"])
    before = rows_with(db, "Quillfeather")
    pointers = [db.scalar(select(TABLES[t].c.pointer).where(TABLES[t].c.id == mine[t])) for t in ("source_versions", "document_exports", "recording_chunks")]
    db.commit()
    a = erase(owner, "matters", world.case_a["id"])

    assert holds(db, "Zephyrine") <= STAYS
    for t in TABLES.values():
        if "matter_id" in t.c:
            assert not db.scalar(select(func.count()).select_from(t).where(t.c.matter_id == uuid.UUID(world.case_a["id"]))), t.name
    db.commit()
    assert not any(storage.blob_path(p).exists() for p in pointers)
    assert rows_with(db, "Quillfeather") == before
    owner.get(f"/matters/{world.case_a['id']}", expect=404)
    assert "Zephyrine" not in json.dumps(owner.get(f"/approvals/{a['id']}"))
    assert owner.get("/ops/audit/verify")["valid"]
    assert "Zephyrine" not in json.dumps(owner.get("/ops/audit?limit=100"))


def test_erasing_keeps_hours_worked_and_ai_spending(owner, world, db, gmail):
    ids = fill(db, owner.user.id, uuid.UUID(world.a["id"]), uuid.UUID(world.case_a["id"]), "Zephyrine")
    db.execute(text("UPDATE time_entries SET status = 'approved', seconds = 1800"))
    db.commit()
    close(owner, world.case_a["id"])
    erase(owner, "matters", world.case_a["id"])
    kept = db.get(m.TimeEntry, ids["time_entries"])
    assert (kept.seconds, kept.matter_id, kept.description) == (1800, None, "")
    assert db.scalar(select(func.sum(m.AiRun.cost))) == Decimal(1)


def test_approval_lists_what_goes_and_a_later_change_stops_it(owner, world, work):
    mid = world.case_a["id"]
    owner.post("/allegations", {"matter_id": mid, "text": "Took stock"})
    owner.upload("statement.txt", b"A statement", client_id=world.a["id"], matter_id=mid)
    work()
    owner.post("/ops/erase/request", {"kind": "matters", "id": mid}, expect=409)  # Still open.
    close(owner, mid)
    a = owner.post("/ops/erase/request", {"kind": "matters", "id": mid})
    assert a["summary"]["removed"]["Allegations"] == 1 and a["summary"]["files"] == ["statement.txt"]
    owner.post(f"/approvals/{a['id']}/execute", expect=409)
    owner.approve(a)
    owner.post("/notes", {"client_id": world.a["id"], "matter_id": mid, "title": "Late note", "body": "x"})
    assert owner.post(f"/approvals/{a['id']}/execute", expect=409)["code"] == "payload_changed"
    assert owner.get(f"/allegations?matter_id={mid}")["items"]


def test_a_hold_stops_erasure_even_after_approval(owner, world):
    mid = world.case_a["id"]
    close(owner, mid)
    a = owner.post("/ops/erase/request", {"kind": "matters", "id": mid})
    owner.approve(a)
    hold = owner.post("/legal-holds", {"client_id": world.a["id"], "reason": "Claim likely"})
    owner.post(f"/approvals/{a['id']}/execute", expect=409)
    owner.post("/ops/erase/request", {"kind": "matters", "id": mid}, expect=409)
    owner.get(f"/matters/{mid}")
    owner.post(f"/legal-holds/{hold['id']}/release", {"reason": "No claim"})
    erase(owner, "matters", mid)


def test_files_and_threads_used_elsewhere_are_kept(owner, world, db, work):
    mid, cid = world.case_a["id"], world.a["id"]
    other = owner.post("/matters", {"client_id": cid, "type": "er_case", "subtype": "grievance", "title": "Rota"})
    shared = owner.upload("shared.txt", b"Shared rota", client_id=cid, matter_id=mid)
    owner.post(f"/sources/{shared['source']['id']}/link/{other['id']}")
    policy = owner.upload("handbook.txt", b"Handbook", client_id=cid, matter_id=mid)
    p = owner.post("/policies", {"client_id": cid, "title": "Handbook", "kind": "handbook"})
    owner.post("/policy-versions", {"policy_id": p["id"], "source_version_id": policy["version"]["id"], "effective_from": "2026-01-01"})
    work()
    close(owner, mid)
    a = erase(owner, "matters", mid)
    assert a["summary"]["files"] == [] and len(a["summary"]["kept"]) == 2
    for v in (shared, policy):
        owner.call("GET", f"/source-versions/{v['version']['id']}/content")
    assert db.get(m.Source, uuid.UUID(shared["source"]["id"])).matter_id == uuid.UUID(other["id"])


def test_only_the_owner_erases_and_never_across_clients(db, http, owner, world):
    from conftest import sign_in

    helper = sign_in(db, http, "member")
    close(owner, world.case_a["id"])
    helper.post("/ops/erase/request", {"kind": "matters", "id": world.case_a["id"]}, expect=403)
    owner.post("/ops/erase/request", {"kind": "clients", "id": world.a["id"]}, expect=422)
    owner.post("/ops/erase/request", {"kind": "matters", "id": str(uuid.uuid4())}, expect=404)
    owner.post("/notes", {"client_id": world.b["id"], "title": "Birch note", "body": "Stays"})
    erase(owner, "matters", world.case_a["id"])
    assert owner.get(f"/matters/{world.case_b['id']}") and owner.get(f"/notes?client_id={world.b['id']}")["items"]


def test_one_archived_record_can_be_erased(owner, world, db):
    mid = world.case_a["id"]
    person = owner.post("/participants", {"matter_id": mid, "name": "Mara Quill", "role": "witness"})
    q = owner.post("/questions", {"matter_id": mid, "participant_id": person["id"], "text": "What happened?"})
    owner.post("/ops/erase/request", {"kind": "participants", "id": person["id"]}, expect=409)  # Archive it first.
    owner.post(f"/participants/{person['id']}/archive", version=person["version"])
    erase(owner, "participants", person["id"])
    owner.get(f"/participants/{person['id']}", expect=404)
    assert owner.get(f"/questions/{q['id']}")["participant_id"] is None
    assert holds(db, "Mara Quill") == set()


def test_retention_rule_for_closed_matters_removes_the_case_record_too(owner, world, db):
    mid = world.case_a["id"]
    owner.post("/allegations", {"matter_id": mid, "text": "Took turnstone stock"})
    close(owner, mid)
    owner.post("/retention-rules", {"category": "closed_matter", "days": 365, "basis": "Agreed policy", "enabled": True})
    assert owner.get("/ops/retention/preview")["remove"] == []
    db.execute(text("UPDATE matters SET closed_at = now() - interval '800 days' WHERE status = 'closed'"))
    db.commit()
    plan = owner.get("/ops/retention/preview")["remove"]
    assert [(x["kind"], x["id"]) for x in plan] == [("matter", mid)]
    a = owner.post("/ops/retention/request")
    owner.approve(a)
    owner.post(f"/approvals/{a['id']}/execute")
    assert holds(db, "turnstone") == set() and holds(db, "Stock handling") == set()
    assert owner.get("/ops/purges")[0]["manifest"]["removed"][0]["id"] == mid


def test_retention_keeps_a_file_for_a_matter_that_is_not_due_yet(owner, world, db):
    other = owner.post("/matters", {"client_id": world.a["id"], "type": "er_case", "subtype": "grievance", "title": "Later matter"})
    shared = m.Source(client_id=uuid.UUID(world.a["id"]), matter_id=uuid.UUID(world.case_a["id"]), title="shared.txt", kind="document", provider="upload", external_id="shared-1")
    db.add(shared)
    db.flush()
    db.add(m.MatterSource(client_id=shared.client_id, matter_id=uuid.UUID(other["id"]), source_id=shared.id))
    db.commit()
    close(owner, world.case_a["id"])
    close(owner, other["id"])
    db.execute(text("UPDATE matters SET closed_at = now() - interval '800 days' WHERE id = :i"), {"i": world.case_a["id"]})
    db.commit()
    owner.post("/retention-rules", {"category": "closed_matter", "days": 365, "basis": "Agreed policy", "enabled": True})
    plan = owner.get("/ops/retention/preview")
    assert [x["kind"] for x in plan["remove"]] == ["matter"]
    assert [(x["title"], x["reason"]) for x in plan["keep"]] == [("shared.txt", "Used in a matter that is not due yet")]
    a = owner.post("/ops/retention/request")
    owner.approve(a)
    owner.post(f"/approvals/{a['id']}/execute")
    db.expire_all()
    kept = db.get(m.Source, shared.id)
    assert kept.state != "purged" and str(kept.matter_id) == other["id"]


# --- Finding a person -------------------------------------------------------------------------------------------
def find(owner, cid, *names):
    return owner.post("/ops/subject-access", {"client_id": cid, "names": list(names)})


def test_search_reaches_every_kind_of_record(owner, world, db, gmail):
    """Every text column that a person can write in is searched, including columns added later."""
    owner.patch(f"/matters/{world.case_a['id']}", {"title": "Zephyrine stock"}, version=world.case_a["version"])
    fill(db, owner.user.id, uuid.UUID(world.a["id"]), uuid.UUID(world.case_a["id"]), "Zephyrine")
    text_out = json.dumps(find(owner, world.a["id"], "Zephyrine"))
    from stratum.services import subject

    skipped = subject.NOT_SEARCHED
    for name in sorted(case_tables() - set(skipped)):
        t = TABLES[name]
        columns = [c for c in t.c if subject.searchable(c)]
        if columns:
            assert f'"kind": "{name}"' in text_out, name


def test_person_is_found_in_typed_records_and_what_is_linked_to_them(owner, world):
    mid, cid = world.case_a["id"], world.a["id"]
    p = owner.post("/participants", {"matter_id": mid, "name": "Mara Quill", "role": "witness", "adjustments": "Needs a quiet room"})
    owner.post("/participants", {"matter_id": mid, "name": "Priya Nandakumar", "role": "manager"})
    owner.post("/allegations", {"matter_id": mid, "text": "Mara Quill shouted at Priya Nandakumar"})
    owner.post("/questions", {"matter_id": mid, "participant_id": p["id"], "text": "Where were you?"})
    owner.post("/notes", {"client_id": cid, "title": "Call", "body": "Spoke to MQ about leave"})
    owner.post("/notes", {"client_id": world.b["id"], "title": "Other client", "body": "Mara Quill at Birch Lane"})
    out = find(owner, cid, "Mara Quill", "MQ")
    kinds = {x["kind"] for x in out}
    assert {"participants", "allegations", "meeting_questions", "knowledge_notes"} <= kinds
    assert "quiet room" in str(out) and "Where were you?" in str(out)
    assert "Priya" not in str(out) and "Birch Lane" not in str(out)
    assert next(x for x in out if x["kind"] == "meeting_questions")["linked"] is True


def test_initials_match_whole_words_and_do_not_unmask_others(owner, world):
    owner.post("/participants", {"matter_id": world.case_a["id"], "name": "Anya Quenby", "role": "manager"})
    owner.post("/notes", {"client_id": world.a["id"], "title": "A", "body": "The plan for an annual review"})
    owner.post("/notes", {"client_id": world.a["id"], "title": "B", "body": "AN met Anya Quenby"})
    out = find(owner, world.a["id"], "AN")
    assert len(out) == 1 and "AN met" in out[0]["text"] and "Anya" not in out[0]["text"]
    owner.post("/ops/subject-access", {"client_id": world.a["id"], "names": ["Mara Quill", "Q"]}, expect=422)


def test_own_contact_details_are_shown_and_others_masked(owner, world):
    owner.post("/contacts", {"client_id": world.a["id"], "name": "Mara Quill", "email": "mara@aldermill.example", "phone": "07700 900123"})
    owner.post("/notes", {"client_id": world.a["id"], "title": "Call", "body": "Mara Quill copied in priya@aldermill.example"})
    out = str(find(owner, world.a["id"], "Mara Quill"))
    assert "mara@aldermill.example" in out and "07700 900123" in out and "priya@aldermill" not in out


def test_gaps_name_what_the_search_could_not_read(owner, world, db, gmail):
    mid, cid = world.case_a["id"], world.a["id"]
    owner.post("/participants", {"matter_id": mid, "name": "Mara Quill", "role": "witness"})
    owner.upload("scan.txt", b"Not read yet", client_id=cid)
    gaps = owner.post("/ops/subject-access/gaps", {"client_id": cid, "names": ["Mara Quill"]})
    assert [x["title"] for x in gaps["files"]] == ["scan.txt"]
    assert [x["id"] for x in gaps["matters"]] == [mid]
    assert owner.post("/ops/subject-access/gaps", {"client_id": world.b["id"], "names": ["Mara Quill"]}) == {"files": [], "recordings": [], "matters": []}


def test_every_model_is_covered_by_the_case_fixture():
    assert len(case_tables()) > 40 and inspect(m.Matter).local_table.name in case_tables()
