"""Templates, drafting, review, approval and export (gate A10)."""

import io

import pymupdf
import pytest
from docx import Document
from docx.shared import Pt
from test_ingestion import docx


def para(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


@pytest.fixture
def template(owner):
    t = owner.post("/templates", {"name": "Outcome letter", "doc_type": "letter"})
    v = owner.post(f"/templates/{t['id']}/versions", {"content": {"type": "doc", "content": [para("Dear {{ name }},"), para("The meeting is on {{ meeting_date }}.")]}})
    return owner.post(f"/template-versions/{v['id']}/approve", version=v["version"])


def text_of(data):
    return "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)


def approve(owner, d):
    d = owner.post(f"/documents/{d['id']}/review", version=d["version"])
    return owner.post(f"/documents/{d['id']}/approve", version=d["version"])


def test_unapproved_template_cannot_be_used(owner, world):
    t = owner.post("/templates", {"name": "X", "doc_type": "letter"})
    v = owner.post(f"/templates/{t['id']}/versions", {"content": {"type": "doc", "content": [para("x")]}})
    owner.post("/documents", {"client_id": world.a["id"], "title": "L", "template_version_id": v["id"]}, expect=409)


def test_missing_fields_block_approval_and_edits_undo_it(owner, world, template):
    full = owner.post("/documents", {"client_id": world.a["id"], "title": "L", "template_version_id": template["id"], "variables": {"name": "Mara"}})
    assert full["missing"] == ["meeting_date"]
    d = owner.post(f"/documents/{full['document']['id']}/review", version=full["document"]["version"])
    owner.post(f"/documents/{d['id']}/approve", version=d["version"], expect=422)
    draft = owner.post(f"/documents/{d['id']}/exports", {"format": "docx"})
    assert draft["watermark"] is True
    full = owner.post(f"/documents/{d['id']}/versions", {"variables": {"name": "Mara", "meeting_date": "4 May 2026"}}, version=d["version"])
    d = approve(owner, full["document"])
    assert d["status"] == "approved" and d["approved_number"] == 2
    final = owner.post(f"/documents/{d['id']}/exports", {"format": "docx"})
    body = text_of(owner.call("GET", f"/exports/{final['id']}/file").content)
    assert final["watermark"] is False and "The meeting is on 4 May 2026." in body and "{{" not in body
    d = owner.get(f"/documents/{d['id']}")
    edited = owner.post(f"/documents/{d['id']}/versions", {"content": {"type": "doc", "content": [para("Changed")]}}, version=d["version"])["document"]
    assert edited["status"] == "draft" and edited["approved_number"] is None
    assert owner.post(f"/documents/{d['id']}/exports", {"format": "docx"})["watermark"] is True


def test_final_document_needs_an_approved_template(owner, world):
    d = owner.post("/documents", {"client_id": world.a["id"], "title": "L", "text": "Free text"})["document"]
    d = owner.post(f"/documents/{d['id']}/review", version=d["version"])
    owner.post(f"/documents/{d['id']}/approve", version=d["version"], expect=409)


def test_word_template_keeps_its_formatting(owner, world, work):
    src = Document()
    p = src.add_paragraph()
    for part in ("Dear {{ na", "me }}"):
        run = p.add_run(part)
        run.bold, run.font.size = True, Pt(17)
    src.sections[0].header.paragraphs[0].text = "Ashdown HR letterhead"
    out = io.BytesIO()
    src.save(out)
    t = owner.post("/templates", {"name": "House letter", "doc_type": "letter"})
    v = owner.call("POST", f"/templates/{t['id']}/versions/docx", files={"file": ("t.docx", out.getvalue())})
    assert [x["name"] for x in v["variables"]] == ["name"]
    work()
    v = owner.post(f"/template-versions/{v['id']}/approve", version=v["version"])
    d = owner.post("/documents", {"client_id": world.a["id"], "title": "L", "template_version_id": v["id"], "variables": {"name": "Mara"}})["document"]
    d = approve(owner, d)
    e = owner.post(f"/documents/{d['id']}/exports", {"format": "docx"})
    made = Document(io.BytesIO(owner.call("GET", f"/exports/{e['id']}/file").content))
    assert made.sections[0].header.paragraphs[0].text == "Ashdown HR letterhead"
    line = next(p for p in made.paragraphs if "Dear" in p.text)
    assert line.text == "Dear Mara" and line.runs[0].bold and line.runs[0].font.size == Pt(17)


def test_pdf_preview_diff_and_word_import(owner, world, work):
    full = owner.post("/documents", {"client_id": world.a["id"], "title": "L", "text": "First sentence. Same."})
    pdf = owner.call("GET", f"/documents/{full['document']['id']}/preview.pdf").content
    text = "".join(p.get_text() for p in pymupdf.open(stream=pdf))
    assert "First sentence" in text and "DRAFT" in text.upper()
    owner.post(f"/documents/{full['document']['id']}/versions", {"content": {"type": "doc", "content": [para("Second sentence. Same.")]}}, version=full["document"]["version"])
    diff = str(owner.get(f"/documents/{full['document']['id']}/compare?before=1&after=2"))
    assert "First" in diff and "Second" in diff
    v = owner.upload("in.docx", docx("Imported words"), client_id=world.a["id"])["version"]
    work()
    d = owner.post("/documents", {"client_id": world.a["id"], "title": "In", "source_version_id": v["id"]})
    assert "Imported words" in d["current"]["text"]


def test_active_content_is_rejected(owner, world):
    for node in ({"type": "script", "content": []}, {"type": "paragraph", "content": [{"type": "text", "text": "x", "marks": [{"type": "link", "attrs": {"href": "javascript:alert(1)"}}]}]}):
        owner.post("/documents", {"client_id": world.a["id"], "title": "x", "content": {"type": "doc", "content": [node]}}, expect=422)


def test_consistency_check_treats_the_text_as_a_source(owner, world, ollama):
    d = owner.post("/documents", {"matter_id": world.case_a["id"], "title": "Report", "text": "The meeting was on 3 March. The meeting was on 4 March."})
    job = owner.post(f"/documents/{d['document']['id']}/check")["ai_job_id"]
    full = owner.get(f"/ai/jobs/{job}")
    assert full["job"]["provider"] == "local" and full["items"][0]["text"].startswith("The meeting") and "3 March" not in full["job"]["instruction"]
