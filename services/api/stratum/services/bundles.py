"""Evidence bundles: a numbered PDF with a linked index and a hash manifest."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from .. import models as m
from .. import storage
from ..converter import runner
from ..converter.core import ConversionError
from ..events import emit
from ..jobs import Permanent, heartbeat, job
from . import ingestion

ROWS = 30


def compose(title: str, reference: str, parts: list[dict[str, Any]]) -> tuple[bytes, list[dict[str, Any]]]:
    """``parts`` have title, pdf and sha256. Returns the bundle and its index with page numbers."""
    import pymupdf

    docs = [pymupdf.open("pdf", p["pdf"]) for p in parts]
    index_pages = -(-max(1, len(parts)) // ROWS)
    index, page_no = [], index_pages + 1
    for i, (part, doc) in enumerate(zip(parts, docs, strict=True), 1):
        index.append({"item": i, "title": part["title"], "source_version_id": part["source_version_id"], "sha256": part["sha256"], "first_page": page_no, "last_page": page_no + doc.page_count - 1})
        page_no += doc.page_count
    out = pymupdf.open()
    for _ in range(index_pages):
        out.new_page(width=595, height=842)
    for doc in docs:
        out.insert_pdf(doc)
    font = pymupdf.Font("helv")
    for n, row in enumerate(index):
        page = out[n // ROWS]
        y = 122 + (n % ROWS) * 22
        label = row["title"]
        while font.text_length(label, 10) > 370:
            label = label[:-2]
        label = label if label == row["title"] else label + "…"
        page.insert_text((50, y), str(row["item"]), fontsize=10)
        page.insert_text((80, y), label.encode("latin-1", "replace").decode("latin-1"), fontsize=10)
        pages = str(row["first_page"]) if row["first_page"] == row["last_page"] else f"{row['first_page']}-{row['last_page']}"
        page.insert_text((480, y), pages, fontsize=10)
        page.insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(45, y - 13, 550, y + 6), "page": row["first_page"] - 1, "to": pymupdf.Point(0, 0)})
    for i in range(index_pages):
        page = out[i]
        page.insert_text((50, 60), title.encode("latin-1", "replace").decode("latin-1")[:80], fontsize=15, fontname="hebo")
        page.insert_text((50, 80), f"{reference}   Index of documents", fontsize=10)
        for x, head in ((50, "No."), (80, "Document"), (480, "Page")):
            page.insert_text((x, 102), head, fontsize=9, fontname="hebo")
        page.draw_line((50, 107), (545, 107), width=0.5)
    total = out.page_count
    for i in range(1, total + 1):
        page = out[i - 1]
        page.clean_contents()
        rect = page.rect
        label = f"{i} of {total}"
        x = rect.width - 50 - font.text_length(label, 9)
        point = pymupdf.Point(x, rect.height - 22) * page.derotation_matrix
        box = pymupdf.Rect(x - 4, rect.height - 34, rect.width - 44, rect.height - 16) * page.derotation_matrix
        page.draw_rect(box, color=None, fill=(1, 1, 1), overlay=True)
        page.insert_text(point, label, fontsize=9, rotate=page.rotation, overlay=True)
    out.set_toc([[1, "Index", 1]] + [[1, f"{r['item']}. {r['title']}", r["first_page"]] for r in index])
    return out.tobytes(garbage=3, deflate=True), index


@job("bundle.build", "export")
def build(db: Session, row: m.Job) -> dict[str, Any]:
    bundle = db.get(m.Bundle, uuid.UUID(row.payload["bundle_id"]))
    if bundle is None:
        raise Permanent("The bundle no longer exists")
    matter = db.get(m.Matter, bundle.matter_id)
    assert matter is not None
    parts = []
    try:
        for n, item in enumerate(bundle.items):
            version = db.get(m.SourceVersion, uuid.UUID(item["source_version_id"]))
            if version is None or version.client_id != bundle.client_id:
                raise ConversionError("A listed source is not available for this client")
            if not ingestion.usable(version):
                raise ConversionError(f"“{item['title']}” has not passed the malware scan")
            if not storage.verify(version.pointer, version.size, version.sha256):
                raise ConversionError(f"“{item['title']}” failed its integrity check")
            path = storage.materialise(version.pointer, version.size, Path(version.filename).suffix)
            try:
                pdf = runner.to_pdf(path, version.mime)
            finally:
                path.unlink(missing_ok=True)
            parts.append({"title": item["title"], "pdf": pdf, "sha256": version.sha256, "source_version_id": str(version.id)})
            heartbeat(db, row, converted=n + 1)
        data, index = compose(bundle.title, matter.reference, parts)
    except ConversionError as exc:
        bundle.status, bundle.error = "failed", str(exc)[:500]
        emit(db, "bundle", {"id": str(bundle.id), "status": "failed"}, bundle.client_id, bundle.matter_id)
        return {"error": str(exc)[:300]}
    source, version = ingestion.add_source(
        db, ingestion.bytes_io(data), f"{matter.reference} bundle.pdf", title=bundle.title, client_id=bundle.client_id, matter_id=bundle.matter_id,
        provider="generated", kind="bundle", access_scope="matter", mime="application/pdf", trusted=True, process=False,
    )  # fmt: skip
    version.extraction_status = "not_applicable"
    bundle.output_version_id, bundle.status, bundle.error = version.id, "ready", None
    bundle.manifest = {"sha256": version.sha256, "pages": index[-1]["last_page"] if index else 1, "index": index, "built_at": m.now().isoformat()}
    emit(db, "bundle", {"id": str(bundle.id), "status": "ready"}, bundle.client_id, bundle.matter_id)
    return {"version_id": str(version.id)}
