from __future__ import annotations

import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from .. import models as m
from .. import storage
from ..ai import gpu, registry
from ..config import get_settings
from ..context import Ctx
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..jobs import Permanent, job
from . import transcribe


@job("capture.transcribe", "gpu")
def voice(db: Session, row: m.Job) -> dict[str, Any]:
    c = db.get(m.Capture, uuid.UUID(row.payload["capture_id"]))
    if c is None or c.audio_version_id is None:
        raise Permanent("The voice note no longer exists")
    v = db.get(m.SourceVersion, c.audio_version_id)
    assert v is not None
    path = storage.materialise(v.pointer, v.size, Path(v.filename).suffix)
    derived = path.with_suffix(".norm.flac")
    try:
        transcribe.normalise(path, derived)
        with gpu.lease(db, f"job:{row.id}", "transcription", speech := registry.speech_model(db)):
            text = " ".join(s["text"] for s in transcribe.run(derived, speech)["segments"])
        c.text, c.status = text or "[No speech was recognised]", "new"
        emit(db, "capture", {"id": str(c.id), "status": "new"}, c.client_id)
        return {"characters": len(text)}
    finally:
        path.unlink(missing_ok=True)
        derived.unlink(missing_ok=True)


def suggest(ctx: Ctx, c: m.Capture) -> m.AiJob:
    from ..ai import runner

    if not c.text.strip():
        raise invalid("Write a note first", text="Required")
    return runner.create(ctx, client_id=c.client_id, matter_id=c.matter_id, task="capture", mode="personal_assistant", instruction="Suggest actions from this note.",
                         inline=[("Quick note", c.text)], target={"kind": "capture", "id": str(c.id)})  # fmt: skip


def when(text: str | None) -> datetime | None:
    try:
        at = datetime.fromisoformat((text or "").strip())
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=ZoneInfo(get_settings().timezone))


def apply(ctx: Ctx, c: m.Capture, choices: list[dict[str, Any]]) -> list[str]:
    """Create only the suggestions that the person ticked, with their edits."""
    if c.status in ("applied", "dismissed"):
        raise conflict("capture_closed", f"This note is already {c.status}")
    made = []
    for x in choices:
        kind, text, at = x["type"], x["text"], x.get("date")
        row: Any
        if kind == "task":
            row = m.Task(title=text[:300], client_id=c.client_id, matter_id=c.matter_id, owner_id=ctx.user.id, due_at=at, basis="Quick note")
        elif kind == "commitment":
            row = m.Commitment(client_id=c.client_id, matter_id=c.matter_id, text=text, due_at=at, source="Quick note")
        elif kind == "chronology":
            if not c.matter_id:
                raise invalid("Choose a matter before adding to a chronology", matter_id="Required")
            if at is None:
                raise invalid("Enter the date this happened", date="Required")
            row = m.ChronologyEvent(client_id=c.client_id, matter_id=c.matter_id, occurred_at=at, text=text, event_type="note", precision="day", author_id=ctx.user.id)
        else:
            raise ApiError(422, "invalid", "That suggestion cannot be applied")
        ctx.check_refs(row)
        ctx.db.add(row)
        ctx.db.flush()
        ctx.audit(f"{row.__tablename__}.created", row, details={"from": "capture"})
        made.append(str(row.id))
    c.status = "applied"
    return made
