import hashlib
import io
import uuid
import zipfile

import pymupdf
import pytest
from sqlalchemy import text as sql
from stratum import models as m
from stratum import storage
from stratum.config import get_settings
from stratum.services import ingestion


def pdf(*pages: str) -> bytes:
    d = pymupdf.open()
    for p in pages:
        d.new_page().insert_text((72, 72), p)
    return d.tobytes()


def docx(*paragraphs: str) -> bytes:
    from docx import Document

    d, out = Document(), io.BytesIO()
    for p in paragraphs:
        d.add_paragraph(p)
    d.save(out)
    return out.getvalue()


def test_hash_dedupe_versions_and_encrypted_at_rest(owner, world, work, db):
    data = b"Synthetic statement about the walrus account."
    first = owner.upload("s.txt", data, client_id=world.a["id"])
    assert first["version"]["sha256"] == hashlib.sha256(data).hexdigest()
    owner.call("POST", "/sources", files={"file": ("s.txt", data)}, data={"source_id": first["source"]["id"]}, expect=409)
    second = owner.call("POST", "/sources", files={"file": ("s.txt", data + b" Amended.")}, data={"source_id": first["source"]["id"]})
    assert second["version"]["number"] == 2
    work()
    assert owner.call("GET", f"/source-versions/{first['version']['id']}/content").content == data  # The original is still there.
    row = db.get(m.SourceVersion, uuid.UUID(first["version"]["id"]))
    blob = storage.blob_path(row.pointer).read_bytes()
    assert b"walrus" not in blob
    assert owner.post(f"/source-versions/{first['version']['id']}/verify")["valid"] is True


def test_original_cannot_be_changed_in_the_database(owner, world, db):
    from sqlalchemy.exc import DBAPIError

    owner.upload("s.txt", b"fixed", client_id=world.a["id"])
    for statement in ("UPDATE source_versions SET sha256 = repeat('0', 64)", "DELETE FROM source_versions", "UPDATE audit_events SET event = 'x'", "DELETE FROM audit_events"):
        with pytest.raises(DBAPIError):
            db.execute(sql(statement))
        db.rollback()


def test_page_locators_for_pdf_docx_and_xlsx(owner, world, work):
    owner.upload("two.pdf", pdf("Opening page about badgers", "The kestrel meeting took place here"), client_id=world.a["id"])
    owner.upload("w.docx", docx("First paragraph", "A lapwing clause sits here"), client_id=world.a["id"])
    from openpyxl import Workbook

    book, out = Workbook(), io.BytesIO()
    book.active.append(["Name", "Dunnock"])
    book.save(out)
    owner.upload("x.xlsx", out.getvalue(), client_id=world.a["id"])
    work()
    hit = owner.get(f"/sources/search?client_id={world.a['id']}&q=kestrel")["items"][0]
    assert hit["locator"]["page"] == 2 and hit["version_number"] == 1
    assert owner.get(f"/sources/search?client_id={world.a['id']}&q=lapwing")["items"]
    assert owner.get(f"/sources/search?client_id={world.a['id']}&q=dunnock")["items"]


@pytest.mark.parametrize(("name", "data"), [("run.exe", b"MZ\x90\x00"), ("fake.pdf", b"MZ\x90\x00 not a pdf"), ("page.html.exe", b"<html>"), ("empty.txt", b"")])
def test_unsafe_or_mislabelled_files_are_refused(owner, world, name, data):
    owner.call("POST", "/sources", files={"file": (name, data)}, data={"client_id": world.a["id"]}, expect=422)


def test_path_traversal_name_is_neutralised(owner, world):
    v = owner.upload("../../etc/passwd.txt", b"hello", client_id=world.a["id"])["version"]
    assert "/" not in v["filename"] and ".." not in v["filename"]


def test_zip_bomb_and_corrupt_pdf_fail_safely(owner, world, work):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", b"\0" * 400_000_000)
    bomb = owner.upload("bomb.docx", out.getvalue(), client_id=world.a["id"])["version"]
    bad = owner.upload("bad.pdf", b"%PDF-1.7\nbroken", client_id=world.a["id"])["version"]
    work(due=True)
    for v in (bomb, bad):
        now = owner.get(f"/source-versions/{v['id']}")["version"]
        assert now["extraction_status"] == "failed" and now["extraction_error"]
        owner.call("GET", f"/source-versions/{v['id']}/content")


def test_required_scan_quarantines_until_clean(owner, world, work, monkeypatch):
    monkeypatch.setattr(get_settings(), "malware_scan", "required")
    v = owner.upload("s.txt", b"quarantined corncrake", client_id=world.a["id"])["version"]
    work()
    owner.get(f"/source-versions/{v['id']}/content", expect=409)
    assert owner.get(f"/sources/search?client_id={world.a['id']}&q=corncrake")["items"] == []


def test_infected_file_is_never_usable(owner, world, work, monkeypatch):
    monkeypatch.setattr(ingestion, "scan_bytes", lambda reader: "infected")
    v = owner.upload("s.txt", b"infected bittern", client_id=world.a["id"])["version"]
    work()
    assert owner.get(f"/source-versions/{v['id']}")["version"]["scan_status"] == "infected"
    owner.get(f"/source-versions/{v['id']}/content", expect=409)
    assert owner.get(f"/sources/search?client_id={world.a['id']}&q=bittern")["items"] == []


def test_vector_and_keyword_results_are_merged(owner, world, work, ollama, db):
    m_row = db.query(m.AiModel).filter_by(name="bge-m3").one()
    m_row.licence_accepted = m_row.enabled = True
    db.commit()
    owner.upload("a.txt", b"The heron allegation concerns overtime.", client_id=world.a["id"])
    work()
    db.expire_all()
    assert db.query(m.SourceChunk).filter(m.SourceChunk.embedding.is_not(None)).count() == 1
    out = owner.get(f"/sources/search?client_id={world.a['id']}&q=overtime")
    assert out["mode"] != "keyword" and out["items"][0]["matched"]


def test_disk_floor_blocks_uploads(owner, world, monkeypatch):
    monkeypatch.setattr(get_settings(), "min_free_disk_bytes", 10**18)
    owner.call("POST", "/sources", files={"file": ("s.txt", b"x")}, data={"client_id": world.a["id"]}, expect=503)


def test_byte_ranges_for_audio_seek(owner, world, work, tmp_path):
    import subprocess

    wav = tmp_path / "t.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", str(wav)], check=True)
    v = owner.upload("t.wav", wav.read_bytes(), client_id=world.a["id"], kind="audio")["version"]
    work()
    part = owner.call("GET", f"/source-versions/{v['id']}/content", headers={"Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == wav.read_bytes()[100:200]
