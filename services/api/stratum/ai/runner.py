"""Build context packages, route, run and verify AI work."""

from __future__ import annotations

import html
import uuid
from decimal import Decimal
from typing import Any

import jsonschema
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import approvals
from .. import models as m
from ..context import Ctx
from ..crypto import canonical_hash, decrypt_json, encrypt_json
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..jobs import Permanent, Retry, enqueue, heartbeat, job
from ..services import ingestion, search
from . import gpu, ollama, prompts, providers, redaction, registry, verify

EXTERNAL = ("anthropic", "openai")
LABELS = {"local": "local model", "anthropic": "Claude API", "openai": "OpenAI API"}
# Newer models think before they answer. The thinking counts towards this limit and is charged, so it needs room.
EXTERNAL_OUTPUT = 8000
# Claude models allow far more. This is about the most that can safely be waited for in one reply.
CLAUDE_OUTPUT = 20_000
RESERVE = 900  # tokens for the system prompt and instruction
SPECIAL = ("health", "medical", "disab", "pregnan", "religio", "belief", "ethnic", "race", "sexual", "trade union", "sickness", "diagnos", "mental")
MIN_CONTEXT = 1200


def out_tokens(task: str) -> int:
    return prompts.OUTPUT_TOKENS.get(task, 1500)


def answer_limit(model: m.AiModel, tokens: int, most: Decimal) -> int:
    """The longest answer from an outside model that costs no more than `most`, but never under the usual limit."""
    if model.provider != "anthropic":
        return EXTERNAL_OUTPUT
    if not model.output_price:
        return CLAUDE_OUTPUT
    left = most - providers.cost(model, _with_margin(tokens), 0)
    return max(EXTERNAL_OUTPUT, min(CLAUDE_OUTPUT, int(left * 1_000_000 / model.output_price)))


def _with_margin(tokens: int) -> int:
    """A quarter more, because the token count is an estimate and the cap is hard."""
    return int(tokens * 1.25)


def sensitivity(texts: list[str]) -> str:
    body = " ".join(texts).lower()
    return "special_category" if any(w in body for w in SPECIAL) else "confidential" if texts else "general"


def render(items: list[m.AiContextItem], text: Any = None) -> str:
    """Delimit untrusted text. Angle brackets are escaped, so content cannot close its own block."""
    out = []
    for i in items:
        body = text(i.text) if text else i.text
        label = text(i.label) if text else i.label
        out.append(f'<source id="{i.reference}" title="{html.escape(label, quote=True)}">\n{html.escape(body, quote=False)}\n</source>')
    return "\n\n".join(out)


def build_context(
    ctx: Ctx, job_row: m.AiJob, version_ids: list[uuid.UUID], use_search: bool, legal_ids: list[uuid.UUID] | None = None, inline: list[tuple[str, str]] | None = None
) -> None:
    db = ctx.db
    if (version_ids or use_search) and job_row.client_id is None:
        raise invalid("Choose a client before selecting sources", client_id="Required")
    db.execute(delete(m.AiContextItem).where(m.AiContextItem.ai_job_id == job_row.id))
    picked: list[tuple[m.SourceChunk, m.SourceVersion, m.Source]] = []
    omitted: list[dict[str, str]] = []
    limit = 10**9 if job_row.comprehensive else 5000
    if version_ids:
        assert job_row.client_id
        stmt = search.scoped(ctx, search.base(), job_row.client_id, job_row.matter_id, all_versions=True).where(m.SourceVersion.id.in_(version_ids))
        rows = list(db.execute(stmt.order_by(m.Source.title, m.SourceVersion.id, m.SourceChunk.ordinal)).tuples())
        have = {v.id for _, v, _ in rows}
        for vid in dict.fromkeys(version_ids):
            if vid not in have:
                version = db.get(m.SourceVersion, vid)
                if version is None or version.client_id != job_row.client_id:
                    raise invalid("A selected source is not available for this client", source_version_ids="Not available")
                if ingestion.usable(version) and version.extraction_status == "done":
                    raise invalid("A selected source is not part of this matter", source_version_ids="Not in this matter")
                omitted.append({"title": version.filename, "reason": version.extraction_error or f"No text available (scan: {version.scan_status}, text: {version.extraction_status})"})
        picked = rows
    if use_search and job_row.instruction:
        assert job_row.client_id
        seen = {c.id for c, _, _ in picked}
        hits, _ = search.search(ctx, job_row.client_id, job_row.instruction[:500], job_row.matter_id, 12, any_term=True)
        picked = [(h.chunk, h.version, h.source) for h in hits if h.chunk.id not in seen] + picked
    used, number = 0, 0
    dropped: dict[str, int] = {}

    def add(label: str, text: str, **kw: Any) -> bool:
        nonlocal used, number
        size = search.tokens(text)
        if used + size > limit and number:
            return False
        number += 1
        used += size
        db.add(m.AiContextItem(ai_job_id=job_row.id, reference=f"S{number}", label=label, text=text, **kw))
        return True

    for title, text in inline or []:
        for chunk in ingestion.split([{"page": None, "text": text}]):
            if not add(title, chunk["text"], locator={"char_start": chunk["char_start"], "char_end": chunk["char_end"]}):
                dropped[title] = dropped.get(title, 0) + 1
    for lid in legal_ids or []:
        row = db.get(m.LegalChunk, lid)
        if row:
            version_row = db.get(m.LegalVersion, row.legal_version_id)
            source_row = db.get(m.LegalSource, version_row.legal_source_id)  # type: ignore[union-attr]
            add(f"{source_row.title} {row.section or ''}".strip(), row.text, legal_chunk_id=row.id, locator={"section": row.section, "url": source_row.url})  # type: ignore[union-attr]
    for c, v, s in picked:
        where = f", page {c.page}" if c.page else ""
        if not add(f"{s.title} (version {v.number}{where})", c.text, source_chunk_id=c.id, source_version_id=v.id, locator=search.locator(c)):
            dropped[s.title] = dropped.get(s.title, 0) + 1
    omitted += [{"title": t, "reason": f"{n} passage(s) left out to fit the model. Use a comprehensive review to cover everything"} for t, n in dropped.items()]
    job_row.omitted = omitted
    db.flush()
    refresh(db, job_row)


def items_for(db: Session, job_id: uuid.UUID) -> list[m.AiContextItem]:
    rows = list(db.scalars(select(m.AiContextItem).where(m.AiContextItem.ai_job_id == job_id)))
    return sorted(rows, key=lambda i: int(i.reference[1:]))


def refresh(db: Session, row: m.AiJob, edited: str | None = None) -> None:
    """Recalculate the estimate, redacted package and its hash. Any change needs a new approval."""
    items = items_for(db, row.id)
    row.sensitivity = sensitivity([i.text for i in items] + [row.instruction])
    if row.provider in (*EXTERNAL, "handoff"):
        if edited is None:
            if row.redact:
                redactor = redaction.Redactor(redaction.known_names(db, row.client_id))
                body = prompts.user(row.task, redactor(row.instruction), render(items, redactor), include_schema=True)
                row.redaction_map = encrypt_json(redactor.map)
            else:
                body = prompts.user(row.task, row.instruction, render(items), include_schema=True)
                row.redaction_map = encrypt_json({})
        else:
            body = edited
        row.redacted_context = body
        row.context_hash = canonical_hash(package(row))
        row.approval_id = None
        if row.status in ("awaiting_approval", "awaiting_import"):
            row.status = "draft"
        tokens = search.tokens(prompts.system(row.mode) + body)
    else:
        body = render(items)
        row.context_hash = canonical_hash({"task": row.task, "mode": row.mode, "instruction": row.instruction, "context": body})
        tokens = search.tokens(prompts.system(row.mode) + row.instruction + body)
    row.estimated_tokens = tokens
    row.estimated_cost = Decimal(0)
    if row.provider in EXTERNAL:
        model = registry.external_model(db, row.provider)
        limit = answer_limit(model, tokens, registry.room_for(db, row))
        row.estimated_cost = providers.cost(model, _with_margin(tokens), limit)


def package(row: m.AiJob) -> dict[str, Any]:
    return {"provider": row.provider, "system": prompts.system(row.mode), "prompt": row.redacted_context, "job": str(row.id)}


def submit(ctx: Ctx, row: m.AiJob) -> m.AiJob:
    if row.status not in ("draft", "awaiting_approval", "failed"):
        raise conflict("already_submitted", f"This job is already {row.status.replace('_', ' ')}")
    if row.provider == "local":
        if row.client_id is None and row.task == "answer" and not items_for(ctx.db, row.id) and not row.instruction.strip():
            raise invalid("Write a request first", instruction="Required")
        _, row.route_reason = registry.choose_local(ctx.db, min(row.estimated_tokens, 8192))
        _queue(ctx.db, row)
        return row
    if row.provider in EXTERNAL:
        most = registry.external_model(ctx.db, row.provider).context_tokens
        if int(row.estimated_tokens * 1.25) > most:
            raise conflict("too_long", f"This request is too long for the model, which is set to {most:,} tokens in Settings. Choose fewer sources")
        registry.check_budget(ctx.db, row, row.estimated_cost)
    approval = ctx.db.get(m.Approval, row.approval_id) if row.approval_id else None
    if approval is None or approval.status in ("rejected", "expired", "used"):
        summary = {
            "provider": row.provider, "estimated_tokens": row.estimated_tokens, "estimated_cost": str(row.estimated_cost), "redacted": row.redact,
            "sensitivity": row.sensitivity, "sources": [i.label for i in items_for(ctx.db, row.id)][:100], "check_by_eye": redaction.residual(row.redacted_context or ""),
        }  # fmt: skip
        approval = approvals.request(ctx, "ai.disclose", row.id, package(row), summary, row.client_id)
        row.approval_id, row.status = approval.id, "awaiting_approval"
        return row
    if approval.status == "pending":
        raise conflict("approval_required", "Approve the exact context first")
    approvals.consume(ctx.db, row.approval_id, "ai.disclose", row.id, package(row))
    ctx.audit("ai.disclosure_approved", row, details={"provider": row.provider, "context_hash": row.context_hash, "tokens": row.estimated_tokens})
    if row.provider == "handoff":
        row.status = "awaiting_import"
    else:
        _queue(ctx.db, row)
    return row


def _queue(db: Session, row: m.AiJob) -> None:
    row.status, row.error = "queued", None
    enqueue(db, "ai.run", {"ai_job_id": str(row.id)}, client_id=row.client_id, matter_id=row.matter_id, max_attempts=1 if row.provider in EXTERNAL else 3,
            priority="overnight" if row.comprehensive else "interactive", idempotency_key=f"ai:{row.id}:{uuid.uuid4().hex}")  # fmt: skip
    emit(db, "ai_job", {"id": str(row.id), "status": "queued"}, row.client_id, row.matter_id)


def save_output(db: Session, row: m.AiJob, parts: list[dict[str, Any]], extra_warnings: list[str] | None = None) -> m.AiOutput:
    sources = {i.reference: i.text for i in items_for(db, row.id)}
    checked, unsupported, warnings = verify.check(verify.merge(parts), sources)
    warnings += extra_warnings or []
    if row.omitted:
        warnings.append(f"{len(row.omitted)} source(s) were partly or wholly left out. See the list of omissions")
    old = db.scalar(select(m.AiOutput).where(m.AiOutput.ai_job_id == row.id))
    if old:
        db.delete(old)
        db.flush()
    out = m.AiOutput(ai_job_id=row.id, content=checked, unsupported_count=unsupported, warnings=warnings)
    db.add(out)
    row.status = "completed"
    emit(db, "ai_job", {"id": str(row.id), "status": "completed"}, row.client_id, row.matter_id)
    db.flush()
    return out


def batches(items: list[m.AiContextItem], budget: int) -> list[list[m.AiContextItem]]:
    out: list[list[m.AiContextItem]] = [[]]
    size = 0
    for i in items:
        need = search.tokens(i.text) + 40
        if out[-1] and size + need > budget:
            out.append([])
            size = 0
        out[-1].append(i)
        size += need
    return out


@job("ai.run", "gpu")
def run(db: Session, row: m.Job) -> dict[str, Any]:
    ai = db.get(m.AiJob, uuid.UUID(row.payload["ai_job_id"]))
    if ai is None or ai.status in ("cancelled", "completed"):
        return {"skipped": ai.status if ai else "missing"}
    final = row.attempts >= row.max_attempts
    try:
        result = _external(db, ai) if ai.provider in EXTERNAL else _local(db, ai, row)
        after_complete(db, ai)
        return result
    except (ollama.ModelError, ollama.OutOfMemory, Permanent, ApiError, Retry) as exc:
        db.rollback()
        ai = db.get(m.AiJob, uuid.UUID(row.payload["ai_job_id"]), populate_existing=True)
        assert ai is not None
        giving_up = final or isinstance(exc, (Permanent, ApiError))
        ai.error, ai.status = str(exc)[:500], "failed" if giving_up else "queued"
        emit(db, "ai_job", {"id": str(ai.id), "status": ai.status}, ai.client_id, ai.matter_id)
        db.commit()
        raise Permanent(str(exc)) if giving_up else Retry(str(exc)) from exc


def _local(db: Session, ai: m.AiJob, row: m.Job) -> dict[str, Any]:
    model, ai.route_reason = registry.choose_local(db, min(ai.estimated_tokens, 8192))
    items = items_for(db, ai.id)
    system, limit = prompts.system(ai.mode), out_tokens(ai.task)
    room = max(MIN_CONTEXT, model.context_tokens - limit - RESERVE - search.tokens(ai.instruction))
    groups = batches(items, room)
    parts: list[dict[str, Any]] = list(row.checkpoint.get("parts", []))
    ai.status = "running"
    emit(db, "ai_job", {"id": str(ai.id), "status": "running"}, ai.client_id, ai.matter_id)
    db.commit()
    warnings = []
    with gpu.lease(db, f"job:{row.id}", "language", model.name):
        for n, group in enumerate(groups):
            if n < len(parts):
                continue
            stage = f"\n\nThis is part {n + 1} of {len(groups)} of the material." if len(groups) > 1 else ""
            user = prompts.user(ai.task, ai.instruction + stage, render(group))
            parsed, cpu = _attempt(db, ai, model.name, system, user, model.context_tokens, limit)
            parts.append(parsed)
            if cpu:
                warnings.append("Ran on the processor instead of the GPU")
            heartbeat(db, row, parts=parts)
            if db.scalar(select(m.AiJob.status).where(m.AiJob.id == ai.id)) == "cancelled":
                raise Permanent("Cancelled")
    save_output(db, ai, parts, sorted(set(warnings)))
    return {"stages": len(groups), "model": model.name}


def _attempt(db: Session, ai: m.AiJob, model: str, system: str, user: str, context: int, limit: int) -> tuple[dict[str, Any], bool]:
    """Call the model with at most two attempts at valid structured output."""
    problem = ""
    for _ in range(2):
        reply = ollama.chat(model, system, user + problem, prompts.SCHEMA, context, limit)
        run_row = m.AiRun(
            ai_job_id=ai.id, provider="ollama", model=model, prompt_version=prompts.version(ai.mode, ai.task), prompt_hash=prompts.digest(system, user),
            input_tokens=reply["input_tokens"], output_tokens=reply["output_tokens"], latency_ms=reply["latency_ms"],
        )  # fmt: skip
        db.add(run_row)
        try:
            parsed = verify.validate(ollama.parse_json(reply["text"]))
            db.commit()
            return parsed, reply["cpu"]
        except (ValueError, jsonschema.ValidationError):
            run_row.status = "failed"
            run_row.error = "The answer was cut off" if reply["truncated"] else "The answer did not match the required structure"
            db.commit()
            problem = "\n\nYour previous reply was not valid. Reply with one short, complete JSON object."
    raise ollama.ModelError("The model did not return a usable answer")


def _external(db: Session, ai: m.AiJob) -> dict[str, Any]:
    name, text = send(db, ai)
    accept_reply(db, ai, text)
    return {"model": name}


def send(db: Session, ai: m.AiJob) -> tuple[str, str]:
    """Send exactly what was approved, and record what it cost. Returns the model and its answer."""
    model = registry.external_model(db, ai.provider)
    registry.check_budget(db, ai, ai.estimated_cost)
    if ai.context_hash != canonical_hash(package(ai)):
        raise Permanent("The context changed after approval")
    ai.status = "running"
    db.commit()
    system, user = prompts.system(ai.mode), ai.redacted_context or ""
    reply = providers.call(ai.provider, model.name, system, user, answer_limit(model, ai.estimated_tokens, ai.estimated_cost))
    run = m.AiRun(
        ai_job_id=ai.id, provider=ai.provider, model=model.name, prompt_version=prompts.version(ai.mode, ai.task), prompt_hash=prompts.digest(system, user),
        input_tokens=reply["input_tokens"], output_tokens=reply["output_tokens"], latency_ms=reply["latency_ms"],
        cost=providers.cost(model, reply["input_tokens"], reply["output_tokens"]),
    )  # fmt: skip
    if reply["truncated"]:
        run.status, run.error = "failed", "The answer was cut off"
    db.add(run)
    db.commit()  # Spending is recorded even if the answer turns out to be unusable.
    if reply["refused"]:
        raise Permanent("The provider declined to answer this request")
    if reply["truncated"]:
        raise Permanent("The answer was cut off at the length limit, and the provider charges for it. Ask for less at once, or use fewer sources")
    return model.name, reply["text"]


def accept_reply(db: Session, ai: m.AiJob, text: str) -> m.AiOutput:
    """Parse an external or pasted answer, put real names back locally, and verify its citations."""
    mapping = decrypt_json(ai.redaction_map) if ai.redaction_map else {}
    try:
        parsed = verify.validate(ollama.parse_json(text))
        warnings: list[str] = []
    except (ValueError, jsonschema.ValidationError):
        if ai.provider != "handoff":
            raise Permanent("The answer did not match the required structure") from None
        parsed = {"summary": "", "claims": [], "draft": text, "items": [], "conflicts": [], "gaps": []}
        warnings = ["The pasted answer was plain text, so none of its statements are checked against sources"]
    parsed = redaction.restore_all(parsed, mapping)
    return save_output(db, ai, [parsed], warnings)


def after_complete(db: Session, ai: m.AiJob) -> None:
    """Attach the draft result to the record that asked for it. Nothing is applied without review."""
    out = db.scalar(select(m.AiOutput).where(m.AiOutput.ai_job_id == ai.id))
    target = ai.target or {}
    if out is None or not target:
        return
    if target.get("kind") == "email":
        email = db.get(m.Email, uuid.UUID(target["id"]))
        if email and email.client_id == ai.client_id:
            for item in out.content["items"]:
                if item["type"] == "classification" and not email.classification:
                    email.classification = item["text"][:60].lower()
                    email.classification_basis = f"Suggested by the {LABELS[ai.provider]}"
                if item["type"] == "urgency" and email.urgency == "unknown" and item["text"].lower().strip(" .") in ("low", "normal", "high"):
                    email.urgency = item["text"].lower().strip(" .")
    elif target.get("kind") == "capture":
        capture = db.get(m.Capture, uuid.UUID(target["id"]))
        if capture and capture.status not in ("applied", "dismissed"):
            capture.suggestions = [{**i, "id": str(n), "applied": False} for n, i in enumerate(out.content["items"]) if i["type"] in ("task", "chronology", "commitment")]
            capture.status = "suggested"


def create(ctx: Ctx, **values: Any) -> m.AiJob:
    """Create, build context for and submit a job from inside another service. An outside provider still waits for approval."""
    versions, use_search = values.pop("version_ids", []), values.pop("use_search", False)
    inline, legal = values.pop("inline", None), values.pop("legal_ids", None)
    row = m.AiJob(user_id=ctx.user.id, provider=registry.default_provider(ctx.db, ctx.is_owner), **values)
    ctx.check_refs(row)
    ctx.db.add(row)
    ctx.db.flush()
    build_context(ctx, row, versions, use_search, legal, inline)
    submit(ctx, row)
    ctx.audit("ai.queued" if row.provider == "local" else "ai.prepared", row, details={"task": row.task, "provider": row.provider})
    return row


def export_package(row: m.AiJob) -> str:
    return f"{prompts.system(row.mode)}\n\n---\n\n{row.redacted_context}"


