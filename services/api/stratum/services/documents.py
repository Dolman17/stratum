from __future__ import annotations

import io
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import approvals, storage
from .. import models as m
from ..context import Ctx
from ..converter import runner
from ..converter.core import DOCX, ConversionError
from ..crypto import canonical_hash
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..integrations import dropbox
from ..integrations.base import Conflict, ProviderError, Temporary, Uncertain, require
from ..jobs import Permanent, Retry, enqueue, job
from . import ingestion, richtext

PUBLISH = "document.publish"
DRAFT = "DRAFT: not approved"


# --- Templates --------------------------------------------------------------------------------------------------
def docx_variables(data: bytes) -> list[str]:
    from docxtpl import DocxTemplate
    from jinja2.sandbox import SandboxedEnvironment

    try:
        found = DocxTemplate(io.BytesIO(data)).get_undeclared_template_variables(SandboxedEnvironment(autoescape=True))
    except Exception as exc:
        raise invalid("The Word template contains a field that could not be read. Use fields such as {{ employee_name }}", file="Invalid field") from exc
    bad = [n for n in found if not re.fullmatch(r"[a-z][a-z0-9_]{0,59}", n)]
    if bad:
        raise invalid(f"Rename these fields to lower case with underscores: {', '.join(sorted(bad)[:5])}", file="Invalid field name")
    return sorted(found)


def render_docx_template(data: bytes, values: dict[str, Any], names: list[str], watermark: str | None) -> bytes:
    from docx.shared import RGBColor
    from docxtpl import DocxTemplate
    from jinja2.sandbox import SandboxedEnvironment

    tpl = DocxTemplate(io.BytesIO(data))
    context = {n: str(values[n]) if str(values.get(n) or "").strip() else f"[MISSING: {n}]" for n in names}
    tpl.render(context, SandboxedEnvironment(autoescape=True))
    if watermark:
        p = tpl.docx.sections[0].header.paragraphs[0] if tpl.docx.sections[0].header.paragraphs else tpl.docx.sections[0].header.add_paragraph()
        run = p.add_run(f"  {watermark}  ")
        run.bold, run.font.color.rgb = True, RGBColor(0xA0, 0x2A, 0x2A)
    out = io.BytesIO()
    tpl.save(out)
    return out.getvalue()


def names_for(db: Session, d: m.Document, version: m.DocumentVersion) -> list[str]:
    names = richtext.variables_in(version.content) if version.content else []
    if d.template_version_id:
        tv = db.get(m.TemplateVersion, d.template_version_id)
        if tv:
            names += [v["name"] for v in tv.variables if v.get("required", True) and (tv.docx_version_id or v["name"] in richtext.variables_in(tv.content))]
    return list(dict.fromkeys(names))


# --- Document versions ------------------------------------------------------------------------------------------
def current(db: Session, d: m.Document) -> m.DocumentVersion:
    row = db.scalar(select(m.DocumentVersion).where(m.DocumentVersion.document_id == d.id, m.DocumentVersion.number == d.current_number))
    if row is None:
        raise ApiError(404, "not_found", "This document has no content yet")
    return row


def add_version(ctx: Ctx, d: m.Document, content: dict[str, Any], variables: dict[str, Any], note: str | None = None, ai: bool = False) -> m.DocumentVersion:
    """Every save is a new version, and any approval ends."""
    if content:
        richtext.validate(content)
    clean = {k: str(v)[:5000] for k, v in variables.items() if re.fullmatch(r"[a-z][a-z0-9_]{0,59}", k)}
    digest = canonical_hash({"content": content, "variables": clean, "template": str(d.template_version_id)})
    previous = ctx.db.scalar(select(m.DocumentVersion).where(m.DocumentVersion.document_id == d.id, m.DocumentVersion.number == d.current_number)) if d.current_number else None
    if previous and previous.content_hash == digest:
        return previous
    row = m.DocumentVersion(client_id=d.client_id, document_id=d.id, number=d.current_number + 1, parent_id=previous.id if previous else None, content=content, variables=clean,
                            text=richtext.text_of(richtext.fill(content, clean)) if content else "\n".join(f"{k}: {v}" for k, v in clean.items()), content_hash=digest,
                            author_id=ctx.user.id, ai_generated=ai, note=note)  # fmt: skip
    ctx.db.add(row)
    d.current_number, d.status = row.number, "draft"
    d.approved_number = d.approved_at = d.approved_by = None
    ctx.db.flush()
    return row


def approve(ctx: Ctx, d: m.Document) -> None:
    ctx.require_owner()
    if d.status not in ("reviewed",):
        raise conflict("not_reviewed", "Mark the document as reviewed first")
    tv = ctx.db.get(m.TemplateVersion, d.template_version_id) if d.template_version_id else None
    if tv is None or tv.status != "approved":
        raise conflict("template_required", "Final documents must use an approved template")
    version = current(ctx.db, d)
    gaps = richtext.missing(names_for(ctx.db, d, version), version.variables)
    if gaps:
        raise invalid("Some template fields are empty", **{n: "Required" for n in gaps})
    if "[TO CONFIRM" in version.text:
        raise invalid("Resolve every [TO CONFIRM] note before approval", content="Unresolved notes")
    d.status, d.approved_number, d.approved_at, d.approved_by = "approved", version.number, m.now(), ctx.user.id


def render(db: Session, d: m.Document, version: m.DocumentVersion, fmt: str) -> tuple[bytes, bool]:
    """Returns the file and whether it carries a draft mark."""
    final = d.approved_number == version.number
    mark = None if final else DRAFT
    tv = db.get(m.TemplateVersion, d.template_version_id) if d.template_version_id else None
    if tv and tv.docx_version_id:
        original = db.get(m.SourceVersion, tv.docx_version_id)
        assert original is not None
        data = render_docx_template(storage.read(original.pointer, original.size), version.variables, [v["name"] for v in tv.variables], mark)
    else:
        data = richtext.to_docx(richtext.fill(version.content, version.variables), d.title, mark)
    if fmt == "pdf":
        with tempfile.NamedTemporaryFile(dir=storage.temp_dir(), suffix=".docx") as fh:
            fh.write(data)
            fh.flush()
            try:
                data = runner.to_pdf(Path(fh.name), DOCX)
            except ConversionError as exc:
                raise ApiError(503, "conversion_failed", str(exc)) from exc
    return data, not final


def export(ctx: Ctx, d: m.Document, fmt: str) -> m.DocumentExport:
    version = current(ctx.db, d)
    data, marked = render(ctx.db, d, version, fmt)
    blob = storage.put_bytes(data)
    row = m.DocumentExport(client_id=d.client_id, document_id=d.id, document_version_id=version.id, format=fmt, watermark=marked, pointer=blob.pointer, size=blob.size, sha256=blob.sha256)
    ctx.db.add(row)
    if d.status == "approved":
        d.status = "exported"
    ctx.db.flush()
    ctx.audit("document.exported", row, details={"format": fmt, "sha256": blob.sha256, "draft": marked})
    return row


# --- Dropbox writeback ------------------------------------------------------------------------------------------
def publish_payload(db: Session, e: m.DocumentExport, path: str) -> dict[str, Any]:
    d = db.get(m.Document, e.document_id)
    assert d is not None
    version = db.get(m.DocumentVersion, e.document_version_id)
    if e.watermark or version is None or d.approved_number != version.number:
        raise conflict("not_approved", "Only an export of the approved version can be published")
    root = next((r for r in db.scalars(select(m.ClientFolderRoot).where(m.ClientFolderRoot.client_id == d.client_id, m.ClientFolderRoot.archived_at.is_(None), m.ClientFolderRoot.writeback_allowed)) if path.lower().startswith(r.path.lower() + "/")), None)
    if root is None or ".." in path.split("/") or path.endswith("/"):
        raise invalid("Choose a file path inside a folder approved for writeback", path="Outside approved folders")
    if not path.lower().endswith(f".{e.format}"):
        raise invalid(f"The file name must end in .{e.format}", path="Wrong extension")
    earlier = db.scalar(select(m.Outbox).where(m.Outbox.topic == PUBLISH, m.Outbox.state == "delivered", m.Outbox.payload["path"].astext == path).order_by(m.Outbox.delivered_at.desc()).limit(1))
    # Stratum may update only the exact revision it wrote before. Anything newer at Dropbox is a conflict.
    return {"export_id": str(e.id), "sha256": e.sha256, "size": e.size, "path": path, "replaces_revision": earlier.payload.get("rev") if earlier else None}


def dropbox_account(db: Session) -> m.IntegrationAccount:
    account = db.scalar(select(m.IntegrationAccount).where(m.IntegrationAccount.provider == "dropbox", m.IntegrationAccount.status == "connected").limit(1))
    if account is None:
        raise conflict("not_connected", "Connect Dropbox before publishing")
    require(account, "files_write", "write files")
    return account


def request_publish(ctx: Ctx, e: m.DocumentExport, path: str) -> m.Approval:
    dropbox_account(ctx.db)
    data = publish_payload(ctx.db, e, path)
    return approvals.request(ctx, PUBLISH, e.id, data, data, e.client_id)


def publish(ctx: Ctx, e: m.DocumentExport, approval_id: uuid.UUID) -> m.Job:
    row = ctx.db.get(m.Approval, approval_id)
    path = (row.summary if row else {}).get("path", "")
    data = publish_payload(ctx.db, e, path)
    approvals.consume(ctx.db, approval_id, PUBLISH, e.id, data)
    ctx.db.add(m.Outbox(topic=PUBLISH, idempotency_key=f"{PUBLISH}:{approval_id}", payload=data))
    ctx.audit("document.approved_publish", e, details={"sha256": e.sha256})
    return enqueue(ctx.db, "document.publish", {"approval_id": str(approval_id)}, client_id=e.client_id, priority="interactive", idempotency_key=f"publish:{approval_id}")


@job("document.publish", "export")
def deliver(db: Session, row: m.Job) -> dict[str, Any]:
    from ..integrations.sync import api_for

    box = db.scalar(select(m.Outbox).where(m.Outbox.idempotency_key == f"{PUBLISH}:{row.payload['approval_id']}").with_for_update())
    if box is None or box.state == "delivered":
        return {"skipped": True}
    e = db.get(m.DocumentExport, uuid.UUID(box.payload["export_id"]))
    assert e is not None
    path, rev = box.payload["path"], box.payload["replaces_revision"]
    data = storage.read(e.pointer, e.size)
    api = api_for(db, dropbox_account(db))

    def done(meta: dict[str, Any]) -> dict[str, Any]:
        box.state, box.delivered_at, box.payload = "delivered", m.now(), {**box.payload, "rev": meta["rev"]}
        e.published_path = path
        d = db.get(m.Document, e.document_id)
        if d and d.status in ("approved", "exported"):
            d.status = "published"
        emit(db, "document", {"id": str(e.document_id), "status": "published"}, e.client_id)
        return {"published": True}

    try:
        if box.attempts:
            there = dropbox.metadata(api, path)
            if there and there.get("content_hash") == dropbox.content_hash(data):
                return done(there)
        box.attempts += 1
        box.state = "uncertain"
        db.commit()
        return done(dropbox.upload(api, path, data, rev))
    except Conflict as exc:
        box.state = "failed"
        db.commit()
        raise Permanent("A different file is already at that path, so nothing was overwritten. Choose another name") from exc
    except Uncertain as exc:
        raise Retry(str(exc), 30) from exc
    except Temporary as exc:
        raise Retry(str(exc), exc.after) from exc
    except ProviderError as exc:
        box.state = "failed"
        db.commit()
        raise Permanent(str(exc)) from exc


def next_template_number(db: Session, template_id: uuid.UUID) -> int:
    return (db.scalar(select(func.max(m.TemplateVersion.number)).where(m.TemplateVersion.template_id == template_id)) or 0) + 1


def import_docx(ctx: Ctx, d: m.Document, version: m.SourceVersion) -> m.DocumentVersion:
    """Read an uploaded Word file into the editor. The original stays available, because conversion can lose formatting."""
    if version.mime != DOCX:
        raise invalid("Choose a Word .docx file", source_version_id="Not a Word document")
    if not ingestion.usable(version):
        raise conflict("quarantined", "This file has not passed the malware scan")
    path = storage.materialise(version.pointer, version.size, ".docx")
    try:
        content = richtext.from_docx_pages(runner.extract(path, version.mime))
    except ConversionError as exc:
        raise invalid(str(exc), source_version_id="Could not be read") from exc
    finally:
        path.unlink(missing_ok=True)
    d.imported_version_id = version.id
    return add_version(ctx, d, content, {}, "Imported from Word. Check the formatting against the original")
