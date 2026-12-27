from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, File, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select

from .. import models as m
from .. import storage
from ..context import Context, Ctx, Owner
from ..converter.core import DOCX
from ..crud import IfMatch, Resource, check_version, read_schema
from ..errors import conflict, invalid, not_found
from ..services import documents as service
from ..services import ingestion, richtext
from .intake import ApprovalOut

router = APIRouter()
DocumentOut = read_schema(m.Document, name="DocumentDetail")
VersionOut = read_schema(m.DocumentVersion)
TemplateVersionOut = read_schema(m.TemplateVersion)
ExportOut = read_schema(m.DocumentExport)


# --- Templates --------------------------------------------------------------------------------------------------
Resource(m.Template, "/templates", create=["client_id", "name", "doc_type", "legal_source_ids"], update=["name", "doc_type", "legal_source_ids"], filters=["client_id", "doc_type", "needs_review"],
         search=["name"], order="name", descending=False, before_create=lambda c, x: c.require_owner(), before_update=lambda c, x, ch: c.require_owner(),
         before_archive=lambda c, x: c.require_owner()).install(router)  # fmt: skip


@router.get("/templates/{id}/versions", response_model=list[TemplateVersionOut], tags=["templates"])
def template_versions(id: uuid.UUID, ctx: Context):
    ctx.get(m.Template, id)
    return ctx.db.scalars(select(m.TemplateVersion).where(m.TemplateVersion.template_id == id).order_by(m.TemplateVersion.number.desc())).all()


class Variable(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")
    label: str = Field("", max_length=200)
    required: bool = True


class TemplateContent(BaseModel):
    content: dict[str, Any]
    variables: list[Variable] = []


def _described(names: list[str], given: list[Variable]) -> list[dict[str, Any]]:
    known = {v.name: v for v in given}
    return [(known.get(n) or Variable(name=n, label=n.replace("_", " ").capitalize())).model_dump() for n in names]


@router.post("/templates/{id}/versions", response_model=TemplateVersionOut, status_code=201, tags=["templates"])
def new_template_version(id: uuid.UUID, body: TemplateContent, ctx: Owner):
    template = ctx.get(m.Template, id, lock=True)
    richtext.validate(body.content)
    row = m.TemplateVersion(template_id=id, client_id=template.client_id, number=service.next_template_number(ctx.db, id), content=body.content, variables=_described(richtext.variables_in(body.content), body.variables))
    ctx.db.add(row)
    ctx.db.flush()
    ctx.audit("template.version", row)
    ctx.db.commit()
    return row


@router.post("/templates/{id}/versions/docx", response_model=TemplateVersionOut, status_code=201, tags=["templates"])
def upload_template(id: uuid.UUID, file: Annotated[UploadFile, File()], ctx: Owner):
    """Use a Word file as the template. Its formatting is kept exactly; {{ fields }} are filled in."""
    template = ctx.get(m.Template, id, lock=True)
    data = file.file.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise invalid("Word templates can be up to 20 MB", file="Too large")
    name = ingestion.safe_name(file.filename or "template.docx")
    if ingestion.detect(name, data[:4096]) != DOCX:
        raise invalid("Choose a Word .docx file", file="Not a Word document")
    names = service.docx_variables(data)
    _, version = ingestion.add_source(ctx.db, ingestion.bytes_io(data), name, title=f"Template: {template.name}", client_id=template.client_id, kind="template", provider="upload")
    row = m.TemplateVersion(template_id=id, client_id=template.client_id, number=service.next_template_number(ctx.db, id), docx_version_id=version.id, variables=_described(names, []))
    ctx.db.add(row)
    ctx.db.flush()
    ctx.audit("template.version", row, details={"sha256": version.sha256})
    ctx.db.commit()
    return row


@router.post("/template-versions/{id}/approve", response_model=TemplateVersionOut, tags=["templates"])
def approve_template(id: uuid.UUID, ctx: Owner, if_match: IfMatch = None):
    row = ctx.get(m.TemplateVersion, id, lock=True)
    check_version(row, if_match)
    if row.status != "draft":
        raise conflict("wrong_state", f"This version is already {row.status}")
    if row.docx_version_id:
        original = ctx.db.get(m.SourceVersion, row.docx_version_id)
        if original is None or not ingestion.usable(original):
            raise conflict("quarantined", "The Word file has not passed the malware scan")
    for old in ctx.db.scalars(select(m.TemplateVersion).where(m.TemplateVersion.template_id == row.template_id, m.TemplateVersion.status == "approved")):
        old.status = "retired"
    row.status, row.approved_at = "approved", m.now()
    template = ctx.get(m.Template, row.template_id, lock=True)
    template.needs_review = False
    ctx.audit("template.approved", row)
    ctx.db.commit()
    return row


# --- Documents --------------------------------------------------------------------------------------------------
class DocumentIn(BaseModel):
    client_id: uuid.UUID | None = None
    matter_id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=300)
    doc_type: str = Field("letter", max_length=60)
    template_version_id: uuid.UUID | None = None
    content: dict[str, Any] | None = None
    variables: dict[str, Any] = {}
    text: str | None = Field(None, max_length=200_000)
    source_version_id: uuid.UUID | None = None
    ai_generated: bool = False


class DocumentFull(BaseModel):
    document: DocumentOut  # type: ignore[valid-type]
    current: VersionOut  # type: ignore[valid-type]
    fields: list[dict[str, Any]]
    missing: list[str]
    word_template: bool
    template_approved: bool


def _full(ctx: Ctx, d: m.Document) -> dict[str, Any]:
    version = service.current(ctx.db, d)
    tv = ctx.db.get(m.TemplateVersion, d.template_version_id) if d.template_version_id else None
    names = service.names_for(ctx.db, d, version)
    known = {v["name"]: v for v in (tv.variables if tv else [])}
    fields = [known.get(n) or {"name": n, "label": n.replace("_", " ").capitalize(), "required": True} for n in names]
    if tv and tv.docx_version_id:
        fields = tv.variables
    return {"document": d, "current": version, "fields": fields, "missing": richtext.missing(names, version.variables),
            "word_template": bool(tv and tv.docx_version_id), "template_approved": bool(tv and tv.status == "approved")}  # fmt: skip


Resource(m.Document, "/documents", create=[], creatable=False, update=["title", "doc_type"], filters=["client_id", "matter_id", "status", "doc_type"], search=["title"], order="updated_at").install(router)


@router.post("/documents", response_model=DocumentFull, status_code=201, tags=["documents"])
def create_document(body: DocumentIn, ctx: Context):
    d = m.Document(client_id=body.client_id, matter_id=body.matter_id, title=body.title, doc_type=body.doc_type, template_version_id=body.template_version_id, current_number=0)
    ctx.check_refs(d)
    tv = ctx.get(m.TemplateVersion, body.template_version_id) if body.template_version_id else None
    if tv and tv.status != "approved":
        raise conflict("template_not_approved", "Choose an approved template version")
    ctx.db.add(d)
    ctx.db.flush()
    if tv:
        tv.used_at = m.now()
        content = body.content or tv.content
        service.add_version(ctx, d, content, body.variables, "Created from template", body.ai_generated)
    elif body.source_version_id:
        version = ctx.get(m.SourceVersion, body.source_version_id)
        if version.client_id != d.client_id:
            raise invalid("That source belongs to a different client", source_version_id="Different client")
        ctx.check_source_for_matter(version, d.matter_id)
        service.import_docx(ctx, d, version)
    else:
        content = body.content or (richtext.from_text(body.text) if body.text else {"type": "doc", "content": [{"type": "paragraph"}]})
        service.add_version(ctx, d, content, body.variables, None, body.ai_generated)
    ctx.audit("document.created", d)
    ctx.db.commit()
    return _full(ctx, d)


@router.get("/documents/{id}/full", response_model=DocumentFull, tags=["documents"])
def read_document(id: uuid.UUID, ctx: Context):
    return _full(ctx, ctx.get(m.Document, id))


class SaveIn(BaseModel):
    content: dict[str, Any] | None = None
    variables: dict[str, Any] | None = None
    note: str | None = Field(None, max_length=500)
    ai_generated: bool = False


@router.post("/documents/{id}/versions", response_model=DocumentFull, status_code=201, tags=["documents"])
def save_version(id: uuid.UUID, body: SaveIn, ctx: Context, if_match: IfMatch = None):
    d = ctx.get(m.Document, id, lock=True)
    check_version(d, if_match)
    if d.archived_at:
        raise conflict("archived", "Restore this document before editing it")
    now = service.current(ctx.db, d)
    row = service.add_version(ctx, d, now.content if body.content is None else body.content, now.variables if body.variables is None else body.variables, body.note, body.ai_generated)
    ctx.audit("document.saved", d, details={"number": row.number})
    ctx.db.commit()
    return _full(ctx, d)


class TemplateChange(BaseModel):
    template_version_id: uuid.UUID


@router.post("/documents/{id}/template", response_model=DocumentFull, tags=["documents"])
def attach_template(id: uuid.UUID, body: TemplateChange, ctx: Context, if_match: IfMatch = None):
    """Set the approved template that this document must follow. The current text is kept."""
    d = ctx.get(m.Document, id, lock=True)
    check_version(d, if_match)
    tv = ctx.get(m.TemplateVersion, body.template_version_id)
    if tv.status != "approved":
        raise conflict("template_not_approved", "Choose an approved template version")
    now = service.current(ctx.db, d)
    d.template_version_id, tv.used_at = tv.id, m.now()
    ctx.check_refs(d)
    service.add_version(ctx, d, now.content, now.variables, "Template set")
    ctx.audit("document.template", d)
    ctx.db.commit()
    return _full(ctx, d)


@router.get("/documents/{id}/versions", response_model=list[VersionOut], tags=["documents"])
def versions(id: uuid.UUID, ctx: Context):
    ctx.get(m.Document, id)
    return ctx.db.scalars(select(m.DocumentVersion).where(m.DocumentVersion.document_id == id).order_by(m.DocumentVersion.number.desc())).all()


@router.get("/documents/{id}/compare", response_model=list[dict[str, Any]], tags=["documents"])
def compare(id: uuid.UUID, ctx: Context, before: int, after: int):
    ctx.get(m.Document, id)
    rows = {v.number: v for v in ctx.db.scalars(select(m.DocumentVersion).where(m.DocumentVersion.document_id == id, m.DocumentVersion.number.in_((before, after))))}
    if {before, after} - set(rows):
        raise invalid("Choose two versions of this document", before="Not found")
    return richtext.compare(rows[before].text, rows[after].text)


@router.post("/documents/{id}/check", status_code=202, tags=["documents"])
def check_consistency(id: uuid.UUID, ctx: Context) -> dict[str, str]:
    """Ask the AI chosen in Settings to look for contradictions in the current version. The text is supplied as a source, not as instructions."""
    from ..ai import runner

    d = ctx.get(m.Document, id)
    version = service.current(ctx.db, d)
    if not version.text.strip():
        raise invalid("Write some text first", content="Empty")
    job = runner.create(ctx, client_id=d.client_id, matter_id=d.matter_id, task="consistency_review", mode="critical_reviewer", instruction=f"Document: {d.title}, version {version.number}",
                        inline=[(f"{d.title}, version {version.number}"[:300], version.text)], target={"kind": "document", "id": str(d.id)})  # fmt: skip
    ctx.db.commit()
    return {"ai_job_id": str(job.id)}


@router.post("/documents/{id}/review", response_model=DocumentOut, tags=["documents"])
def review(id: uuid.UUID, ctx: Context, if_match: IfMatch = None):
    d = ctx.get(m.Document, id, lock=True)
    check_version(d, if_match)
    if d.status != "draft":
        raise conflict("wrong_state", f"This document is already {d.status}")
    d.status = "reviewed"
    ctx.audit("document.reviewed", d, details={"number": d.current_number})
    ctx.db.commit()
    return d


@router.post("/documents/{id}/approve", response_model=DocumentOut, tags=["documents"])
def approve(id: uuid.UUID, ctx: Owner, if_match: IfMatch = None):
    d = ctx.get(m.Document, id, lock=True)
    check_version(d, if_match)
    service.approve(ctx, d)
    ctx.audit("document.approved", d, details={"number": d.approved_number})
    ctx.db.commit()
    return d


@router.get("/documents/{id}/preview.pdf", tags=["documents"], response_class=Response)
def preview(id: uuid.UUID, ctx: Context, version: int | None = None):
    d = ctx.get(m.Document, id)
    row = service.current(ctx.db, d)
    if version is not None and version != row.number:
        found = ctx.db.scalar(select(m.DocumentVersion).where(m.DocumentVersion.document_id == id, m.DocumentVersion.number == version))
        if found is None:
            raise invalid("That version does not exist", version="Not found")
        row = found
    data, _ = service.render(ctx.db, d, row, "pdf")
    return Response(data, media_type="application/pdf", headers={"Cache-Control": "no-store", "Content-Disposition": "inline; filename=preview.pdf"})


class ExportIn(BaseModel):
    format: Literal["docx", "pdf"]


@router.post("/documents/{id}/exports", response_model=ExportOut, status_code=201, tags=["documents"])
def export(id: uuid.UUID, body: ExportIn, ctx: Context):
    row = service.export(ctx, ctx.get(m.Document, id, lock=True), body.format)
    ctx.db.commit()
    return row


@router.get("/documents/{id}/exports", response_model=list[ExportOut], tags=["documents"])
def exports(id: uuid.UUID, ctx: Context):
    ctx.get(m.Document, id)
    return ctx.db.scalars(select(m.DocumentExport).where(m.DocumentExport.document_id == id).order_by(m.DocumentExport.created_at.desc())).all()


def _export(ctx: Ctx, id: uuid.UUID) -> m.DocumentExport:
    row = ctx.db.get(m.DocumentExport, id)
    if row is None:
        raise not_found()
    ctx.get(m.Document, row.document_id)  # Scope comes from the document, which carries the matter.
    return row


@router.get("/exports/{id}/file", tags=["documents"], response_class=Response)
def download(id: uuid.UUID, ctx: Context):
    row = _export(ctx, id)
    d = ctx.get(m.Document, row.document_id)
    data = storage.read(row.pointer, row.size)
    name = quote(ingestion.safe_name(f"{d.title}{' DRAFT' if row.watermark else ''}.{row.format}"))
    ctx.audit("document.downloaded", row, details={"sha256": row.sha256})
    ctx.db.commit()
    return Response(data, media_type="application/pdf" if row.format == "pdf" else DOCX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}", "Cache-Control": "no-store"})


class PublishIn(BaseModel):
    path: str = Field(min_length=2, max_length=1000, pattern=r"^/")


@router.post("/exports/{id}/request-publish", response_model=ApprovalOut, status_code=201, tags=["documents"])
def request_publish(id: uuid.UUID, body: PublishIn, ctx: Owner):
    row = service.request_publish(ctx, _export(ctx, id), body.path)
    ctx.db.commit()
    return row
