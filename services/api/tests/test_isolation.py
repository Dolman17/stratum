"""Client and matter separation at query, search, export and AI boundaries (gate A01)."""

import re
import uuid

import pytest
from conftest import answer, sign_in
from stratum import models as m


@pytest.fixture
def member(http, db, owner, world):
    who = sign_in(db, http, "member")
    owner.post(f"/auth/users/{who.user.id}/access", {"client_id": world.a["id"]})
    return who


def test_lists_and_reads_are_scoped(member, world):
    assert [c["id"] for c in member.get("/clients")["items"]] == [world.a["id"]]
    assert [x["id"] for x in member.get("/matters")["items"]] == [world.case_a["id"]]
    member.get(f"/matters/{world.case_b['id']}", expect=404)
    member.get(f"/clients/{world.b['id']}", expect=404)
    member.post(f"/clients/{world.b['id']}/briefing", expect=404)
    assert member.get("/search?q=Rota") == []
    member.get(f"/time/report?start=2026-01-01&end=2026-12-31&client_id={world.b['id']}", expect=404)


def test_cannot_write_across_clients(member, owner, world):
    member.post("/tasks", {"client_id": world.b["id"], "title": "x"}, expect=404)
    member.post("/tasks", {"matter_id": world.case_b["id"], "title": "x"}, expect=404)
    # Even the owner cannot attach one client's matter to another client.
    owner.post("/tasks", {"client_id": world.a["id"], "matter_id": world.case_b["id"], "title": "x"}, expect=422)
    allegation = owner.post("/allegations", {"matter_id": world.case_b["id"], "text": "Late"})
    source = owner.upload("a.txt", b"Alder evidence text", client_id=world.a["id"])["version"]
    owner.post("/evidence-links", {"matter_id": world.case_b["id"], "allegation_id": allegation["id"], "source_version_id": source["id"], "relation": "supports"}, expect=422)


def test_database_itself_rejects_cross_client_links(db, world, owner):
    from sqlalchemy.exc import IntegrityError

    db.add(m.Deadline(client_id=uuid.UUID(world.a["id"]), matter_id=uuid.UUID(world.case_b["id"]), title="x", due_at=m.now(), basis="agreed", source="x"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_search_export_and_ai_stay_inside_one_client(member, owner, world, work, ollama):
    owner.upload("a.txt", b"The zebra stock sheet was missing on Tuesday.", client_id=world.a["id"], matter_id=world.case_a["id"])
    b = owner.upload("b.txt", b"The zebra rota was changed without notice.", client_id=world.b["id"], matter_id=world.case_b["id"])
    work()
    hits = owner.get(f"/sources/search?client_id={world.a['id']}&q=zebra")["items"]
    assert len(hits) == 1 and "stock" in hits[0]["text"]
    member.get(f"/sources/search?client_id={world.b['id']}&q=zebra", expect=404)
    member.get(f"/source-versions/{b['version']['id']}/content", expect=404)
    owner.get(f"/sources/search?client_id={world.a['id']}&matter_id={world.case_b['id']}&q=zebra", expect=422)

    owner.post("/ai/jobs", {"client_id": world.a["id"], "instruction": "x", "source_version_ids": [b["version"]["id"]]}, expect=422)
    job = owner.post("/ai/jobs", {"client_id": world.a["id"], "instruction": "zebra", "use_search": True})
    assert job["items"] and all("rota" not in i["text"] for i in job["items"])
    ollama.replies = [answer(summary="ok")]
    owner.post(f"/ai/jobs/{job['job']['id']}/submit", version=job["job"]["version"])
    work()
    assert "rota" not in ollama.chats[0]["messages"][1]["content"]
    other = owner.post("/ai/jobs", {"client_id": world.b["id"], "instruction": "x"})
    member.get(f"/ai/jobs/{other['job']['id']}", expect=404)
    member.get(f"/ai/jobs/{other['job']['id']}/export", expect=403)


def test_matter_only_grant_hides_the_rest_of_the_client(http, db, owner, world, work):
    second = owner.post("/matters", {"client_id": world.a["id"], "type": "advisory", "title": "Private query"})
    inside = owner.upload("in.txt", b"Visible heron note", client_id=world.a["id"], matter_id=world.case_a["id"])
    outside = owner.upload("out.txt", b"Hidden heron note", client_id=world.a["id"], matter_id=second["id"])
    owner.post(f"/sources/{inside['source']['id']}/link/{world.case_a['id']}")
    work()
    who = sign_in(db, http, "member")
    owner.post(f"/auth/users/{who.user.id}/access", {"client_id": world.a["id"], "matter_id": world.case_a["id"]})
    assert [x["id"] for x in who.get("/matters")["items"]] == [world.case_a["id"]]
    who.get(f"/sources/{outside['source']['id']}", expect=404)
    who.get(f"/sources/search?client_id={world.a['id']}&q=heron", expect=404)
    hits = who.get(f"/sources/search?client_id={world.a['id']}&matter_id={world.case_a['id']}&q=heron")["items"]
    assert [h["text"] for h in hits] == ["Visible heron note"]
    who.post(f"/clients/{world.a['id']}/briefing", expect=404)


def test_restricted_source_stays_in_its_matter(owner, world, work):
    second = owner.post("/matters", {"client_id": world.a["id"], "type": "advisory", "title": "Other"})
    v = owner.upload("secret.txt", b"Restricted plover letter", client_id=world.a["id"], matter_id=world.case_a["id"], access_scope="matter")["version"]
    work()
    assert owner.get(f"/sources/search?client_id={world.a['id']}&q=plover")["items"] == []
    assert owner.get(f"/sources/search?client_id={world.a['id']}&matter_id={second['id']}&q=plover")["items"] == []
    owner.post("/chronology", {"matter_id": second["id"], "occurred_at": "2026-03-01T10:00:00Z", "text": "x", "source_version_id": v["id"]}, expect=422)


def test_every_record_route_refuses_another_clients_person(member, owner, world, db):
    """Reads each kind of client B record as someone who only has client A."""
    cid, mid = world.b["id"], world.case_b["id"]
    made = {
        "/contacts": owner.post("/contacts", {"client_id": cid, "name": "Dana"}), "/participants": owner.post("/participants", {"matter_id": mid, "name": "Dana", "role": "witness"}),
        "/tasks": owner.post("/tasks", {"matter_id": mid, "title": "t"}), "/allegations": owner.post("/allegations", {"matter_id": mid, "text": "t"}),
        "/deadlines": owner.post("/deadlines", {"matter_id": mid, "title": "t", "due_at": "2026-05-01T09:00:00Z", "basis": "agreed", "source": "Call"}),
        "/advice": owner.post("/advice", {"matter_id": mid, "question": "q"}), "/meetings": owner.post("/meetings", {"matter_id": mid, "title": "t", "starts_at": "2026-05-01T09:00:00Z"}),
        "/settlements": owner.post("/settlements", {"matter_id": mid, "employee_name": "Dana"}), "/notes": owner.post("/notes", {"client_id": cid, "title": "n", "body": "b"}),
        "/research": owner.post("/research", {"client_id": cid, "question": "q", "jurisdiction": "england_wales", "as_at": "2026-05-01"}), "/drafts": owner.post("/drafts", {"client_id": cid, "subject": "s", "body": "b"}),
        "/time/entries": owner.post("/time/entries", {"client_id": cid, "starts_at": "2026-05-01T09:00:00Z", "ends_at": "2026-05-01T10:00:00Z", "description": "d"}),
        "/captures": owner.post("/captures", {"client_id": cid, "text": "note"}), "/policies": owner.post("/policies", {"client_id": cid, "title": "p"}),
    }  # fmt: skip
    doc = owner.post("/documents", {"client_id": cid, "title": "d", "text": "hello"})["document"]
    made["/documents"] = doc
    for path, row in made.items():
        member.get(f"{path}/{row['id']}", expect=404)
        assert member.get(path)["items"] == [], path
        member.patch(f"{path}/{row['id']}", {}, row["version"], expect=404)
    member.get(f"/documents/{doc['id']}/full", expect=404)
    member.get(f"/documents/{doc['id']}/preview.pdf", expect=404)
    assert member.get("/approvals") == []


def test_events_only_reach_people_with_access(member, owner, world):
    cursor = member.get("/events/poll")["cursor"]
    owner.upload("b.txt", b"for birch", client_id=world.b["id"])
    assert member.get(f"/events/poll?cursor={cursor}")["events"] == []
    owner.upload("a.txt", b"for alder", client_id=world.a["id"])
    assert member.get(f"/events/poll?cursor={cursor}")["events"]
    assert "for alder" not in str(owner.get("/events/poll?cursor=0"))


def test_precedents_are_the_only_shared_text_and_hold_no_names(member, owner, world):
    owner.post("/participants", {"matter_id": world.case_b["id"], "name": "Saoirse Vantongeren", "role": "subject"})
    a = owner.post("/advice", {"matter_id": world.case_b["id"], "question": "Can we?", "draft": "Tell Saoirse Vantongeren to appeal."})
    owner.post(f"/advice/{a['id']}/precedent", {"text": "An employee may appeal in writing."}, expect=409)
    a = owner.post(f"/advice/{a['id']}/approve", {"acknowledge_unsupported": True}, version=a["version"])
    named = owner.post(f"/advice/{a['id']}/precedent", {"text": "Birch Lane Care should let Saoirse Vantongeren appeal."})
    assert any("Saoirse" in f for f in named["flags"])
    owner.post(f"/advice/{a['id']}/precedent/decide", {"approve": True}, expect=422)
    assert member.get("/precedents") == []
    owner.post(f"/advice/{a['id']}/precedent", {"text": "An employee may appeal in writing within the policy's time limit."})
    owner.post(f"/advice/{a['id']}/precedent/decide", {"approve": True})
    found = member.get("/precedents?q=appeal")
    assert len(found) == 1 and not re.search("Birch|Saoirse|client_id", str(found))
