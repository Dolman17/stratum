"""Reading scans, Outlook messages, archives and recordings, and where in a document each passage is. All content is made up."""

import io
import json
import struct
import subprocess
import uuid
import zipfile
from email.message import EmailMessage

import pytest
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from stratum import models as m
from stratum.converter import core, mail, ocr
from stratum.services import analysis, citations


def outlook(streams: dict[tuple[str, ...], bytes]) -> bytes:
    """A small Outlook message file: storages and short streams, as Outlook writes them."""
    entries: list[dict] = [{"name": "Root Entry", "type": 5, "kids": []}]
    where = {(): 0}
    mini, fat = b"", []
    for path, data in streams.items():
        for n in range(1, len(path)):
            if path[:n] not in where:
                where[path[:n]] = len(entries)
                entries[where[path[: n - 1]]]["kids"].append(len(entries))
                entries.append({"name": path[n - 1], "type": 1, "kids": []})
        start = len(mini) // 64
        blocks = max(1, -(-len(data) // 64))
        fat += [start + i + 1 for i in range(blocks - 1)] + [0xFFFFFFFE]
        mini += data.ljust(blocks * 64, b"\0")
        entries[where[path[:-1]]]["kids"].append(len(entries))
        entries.append({"name": path[-1], "type": 2, "kids": [], "start": start, "size": len(data)})
    nil = 0xFFFFFFFF
    right = {a: b for e in entries for a, b in zip(e["kids"], e["kids"][1:], strict=False)}
    sectors = lambda data: -(-len(data) // 512)  # noqa: E731
    minifat = b"".join(struct.pack("<I", x) for x in fat)
    dirs = -(-len(entries) // 4)
    at = {"dir": 1, "minifat": 1 + dirs, "mini": 1 + dirs + sectors(minifat)}
    table = b""
    for n, e in enumerate(entries):
        name = (e["name"] + "\0").encode("utf-16-le")
        start, size = (at["mini"], len(mini)) if n == 0 else (e.get("start", 0), e.get("size", 0))
        table += name.ljust(64, b"\0") + struct.pack("<HBBIII", len(name), e["type"], 1, nil, right.get(n, nil), e["kids"][0] if e["kids"] else nil) + bytes(36) + struct.pack("<IQ", start, size)
    body = [table.ljust(dirs * 512, b"\0"), minifat.ljust(sectors(minifat) * 512, b"\xff"), mini.ljust(sectors(mini) * 512, b"\0")]
    chain, n = [0xFFFFFFFD], 1
    for part in body:
        count = len(part) // 512
        chain += [n + i + 1 for i in range(count - 1)] + [0xFFFFFFFE]
        n += count
    head = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(16) + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + bytes(6) + struct.pack("<IIIIIIIII", 0, 1, at["dir"], 0, 4096, at["minifat"], sectors(minifat), 0xFFFFFFFE, 0) + struct.pack("<I", 0)
    return head.ljust(512, b"\xff") + b"".join(struct.pack("<I", x) for x in chain).ljust(512, b"\xff") + b"".join(body)


def text(tag, words):
    return f"__substg1.0_{tag}001F", words.encode("utf-16-le")


@pytest.fixture
def message(tmp_path):
    first, second = "__attach_version1.0_#00000000", "__attach_version1.0_#00000001"
    top = dict([text("0037", "Gate log"), text("0C1A", "Pat Okoro"), text("5D01", "pat@example.test"), text("0E04", "Rowan Ashdown"), text("007D", "Date: Tue, 3 Nov 2026 09:12:00 +0000\r\n"), text("1000", "The delivery note was left in the office.")])
    streams = {("__properties_version1.0",): bytes(32), **{(k,): v for k, v in top.items()}, (first, text("3707", "")[0]): "note.txt".encode("utf-16-le"), (first, "__substg1.0_37010102"): b"Signed out at 07:10.", (second, "__substg1.0_37010102"): b"no name"}
    path = tmp_path / "a.msg"
    path.write_bytes(outlook(streams))
    return path


def picture(words, size=(1240, 700)):
    img = Image.new("RGB", size, "white")
    draw, font = ImageDraw.Draw(img), ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34)
    for n, line in enumerate(words):
        draw.text((80, 80 + n * 70), line, fill="black", font=font)
    return img


def spans(page):
    return [(page["text"][a:b], where) for a, b, where in page["layout"]["spans"]]


def test_an_outlook_message_and_its_attachments(message):
    page = core.extract(message, core.MSG)[0]
    assert page["layout"]["kind"] == "email" and page["layout"]["subject"] == "Gate log" and page["layout"]["sent"].startswith("Tue, 3 Nov 2026")
    assert spans(page)[1] == ("The delivery note was left in the office.", {"part": "message"}) and "Pat Okoro <pat@example.test>" in spans(page)[0][0]
    with zipfile.ZipFile(io.BytesIO(mail.unpack(message, core.MSG))) as z:
        index = json.loads(z.read("index.json"))
        assert [x["name"] for x in index] == ["note.txt", "attachment-2"] and z.read(index[0]["part"]) == b"Signed out at 07:10."
    message.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1 broken")
    with pytest.raises(core.ConversionError):
        core.extract(message, core.MSG)


def test_an_email_file_with_a_message_inside(tmp_path):
    inner = EmailMessage()
    inner["Subject"] = "Earlier"
    inner.set_content("Earlier words")
    x = EmailMessage()
    x["Subject"], x["From"], x["Date"] = "Outer", "Lee Frost <lee@example.test>", "Tue, 3 Nov 2026 09:12:00 +0000"
    x.set_content("See attached.")
    x.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf", filename="../../log.pdf")
    x.add_attachment(inner)
    path = tmp_path / "a.eml"
    path.write_bytes(bytes(x))
    with zipfile.ZipFile(io.BytesIO(mail.unpack(path, "message/rfc822"))) as z:
        index = json.loads(z.read("index.json"))
        assert len(index) == 2 and index[0]["name"].endswith("log.pdf") and z.namelist() == ["0000", "0001", "index.json"]  # Names of files are never used as paths.
        assert b"Earlier words" in z.read("0001")


def test_a_scan_is_read_with_the_place_of_every_line(tmp_path):
    img = picture(["Gate log for the north door", "Released two pallets at 07:10"])
    png, pdf = tmp_path / "a.png", tmp_path / "a.pdf"
    img.save(png)
    img.save(pdf, resolution=150)
    assert core.extract(png, "image/png") == [{"page": 1, "text": "", "scanned": True}]
    assert core.extract(pdf, "application/pdf")[0]["scanned"] is True
    for path, mime in ((png, "image/png"), (pdf, "application/pdf")):
        page = ocr.recognise(path, mime, [1])[0]
        lines = dict(spans(page))
        assert "Released two pallets at 07:10" in lines and page["layout"]["quality"] > 70
        x0, y0, x1, y1 = lines["Released two pallets at 07:10"]
        assert 0 < x0 < x1 < page["layout"]["width"] and 0 < y0 < y1 < page["layout"]["height"]
    png.write_bytes(b"not a picture")
    with pytest.raises(core.ConversionError):
        ocr.recognise(png, "image/png", [1])


def test_places_in_a_word_file_a_workbook_and_a_pdf(tmp_path):
    import pymupdf
    from docx import Document
    from openpyxl import Workbook

    d = Document()
    d.add_heading("Findings", 1)
    d.add_paragraph("The second pallet was signed out.")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "07:10", "North door"
    d.save(tmp_path / "a.docx")
    found = dict(spans(core.extract(tmp_path / "a.docx", core.DOCX)[0]))
    assert found["The second pallet was signed out."] == {"paragraph": 2, "heading": "Findings"} and found["07:10 | North door"] == {"table": 1, "row": 1, "heading": "Findings"}
    b = Workbook()
    b.active.title = "Rota"
    b.active["B3"], b.active["C3"] = "Marsh", 1
    b.save(tmp_path / "a.xlsx")
    page = core.extract(tmp_path / "a.xlsx", core.XLSX)[0]
    assert page["layout"]["sheet"] == "Rota" and ("Marsh", "B3") in spans(page) and ("1", "C3") in spans(page)
    p = pymupdf.open()
    p.new_page().insert_text((72, 100), "Signed out by J Marsh")
    p.save(tmp_path / "a.pdf")
    page = core.extract(tmp_path / "a.pdf", "application/pdf")[0]
    words, box = next(x for x in spans(page) if "Marsh" in x[0])
    assert words == "Signed out by J Marsh" and 60 < box[0] < 80 and 80 < box[1] < 100 and "scanned" not in page


def test_a_scan_that_was_uploaded_can_be_cited_by_its_place(owner, world, db, work):
    out = io.BytesIO()
    picture(["Gate log for the north door", "Released two pallets at 07:10"]).save(out, "PNG")
    owner.upload("scan.png", out.getvalue(), client_id=world.a["id"], matter_id=world.case_a["id"])
    work(None)
    db.expire_all()
    chunk = db.scalar(select(m.SourceChunk).where(m.SourceChunk.text.contains("Released two pallets")))
    assert chunk is not None and chunk.page == 1
    v = db.get(m.SourceVersion, chunk.source_version_id)
    assert v.extraction_status == "done"
    body = "".join(db.scalars(select(m.SourceChunk.text).where(m.SourceChunk.source_version_id == v.id)))
    at = body.index("Released two pallets")
    where, precision, note = citations.place(db, v, db.get(m.Source, v.source_id), at, at + 20, body)
    assert where["scanned"] and len(where["boxes"]) == 1 and precision == "exact" and "Check the words against the picture" in note


def test_a_recording_is_only_transcribed_after_somebody_says_it_is_allowed(owner, world, db, work, tmp_path, monkeypatch):
    path = tmp_path / "t.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=2", str(path)], check=True)
    monkeypatch.setattr(analysis.transcribe, "run", lambda *a, **k: {"segments": [{"start_ms": 61000, "end_ms": 64000, "text": "The gate was open.", "confidence": 0.9, "flag": None}]})
    owner.upload("call.wav", path.read_bytes(), client_id=world.a["id"], matter_id=world.case_a["id"])
    work(None)
    db.expire_all()
    v = db.scalar(select(m.SourceVersion).where(m.SourceVersion.filename == "call.wav"))
    chunks = lambda: db.scalars(select(m.SourceChunk).where(m.SourceChunk.source_version_id == v.id)).all()  # noqa: E731
    assert not chunks() and v.extraction_status != "done"
    owner.post(f"/source-versions/{v.id}/transcribe", {"permission_note": ""}, expect=422)
    owner.post(f"/source-versions/{v.id}/transcribe", {"permission_note": "Everybody on the call agreed"})
    work(None, due=True)
    db.expire_all()
    assert [c.text for c in chunks()] == ["[00:01:01] The gate was open."]
    assert db.scalar(select(m.AuditEvent).where(m.AuditEvent.event == "recording.transcribe")).details["permission"] == "Everybody on the call agreed"


def test_hearing_settings_have_safe_limits_and_only_the_owner_changes_them(owner, db, http):
    from conftest import sign_in

    now = owner.get("/settings/hearings")
    assert now["lead_hours"] == 6 and now["prepare_automatically"] and now["folder_interval_minutes"] == 5
    body = {k: v for k, v in now.items() if k != "since"}
    assert owner.call("PUT", "/settings/hearings", json={**body, "lead_hours": 12, "notify_ready": False})["lead_hours"] == 12
    for bad in ({"lead_hours": 0}, {"lead_hours": 500}, {"folder_interval_minutes": 0}, {"send_to_cloud": True}):
        owner.call("PUT", "/settings/hearings", json={**body, **bad}, expect=422)
    sign_in(db, http, "member").call("PUT", "/settings/hearings", json=body, expect=403)


def test_the_page_of_a_reference_is_shown_from_the_version_that_was_used(owner, world, db, work, http):
    from conftest import sign_in

    out = io.BytesIO()
    picture(["Gate log for the north door", "Released two pallets at 07:10"]).save(out, "PDF", resolution=150)
    owner.upload("scan.pdf", out.getvalue(), client_id=world.a["id"], matter_id=world.case_a["id"])
    owner.upload("a.txt", b"Released two pallets at 07:10", client_id=world.a["id"], matter_id=world.case_a["id"])
    work(None)
    owner.get(f"/matters/{world.case_a['id']}/register")
    from stratum.services import register

    refs = {}
    for d in register.eligible(db, uuid.UUID(world.case_a["id"])):
        refs[d.version.filename] = citations.issue(db, d.doc.matter_id, d.doc, d.source, d.version, "Released two pallets").id
    db.commit()
    shot = owner.get(f"/citations/{refs['scan.pdf']}/page")
    shown = owner.get(f"/citations/{refs['scan.pdf']}")
    assert shown["passage"].startswith("Released two pallets") and shown["locator"]["boxes"] and shown["where"].startswith("page 1")
    assert Image.open(io.BytesIO(shot.content)).width > 500
    owner.get(f"/citations/{refs['a.txt']}/page", expect=404)
    sign_in(db, http, "member").get(f"/citations/{refs['scan.pdf']}/page", expect=404)
