"""How far the AI has got with a case: what runs now, what waits and why, and how much is left.

Only what is known is shown. Reading is measured by the length of the text, because one document can be a hundred times as long as another.
Where a step cannot be measured there is no number, and a time is given only after a part of the same work has been timed."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from . import register

RECENT = timedelta(minutes=10)  # How long something that has finished is still shown.
STEPS = {  # Kinds of work beside the reading, in the order they are shown.
    "case.policies": ("policies", "Comparing the policies"), "hearing.write": ("script", "Writing the script"), "hearing.claude": ("review", "Claude's review"),
    "case.transcribe": ("recording", "Turning a recording into text"), "hearing.record": ("record", "Making the hearing record"), "case.answer": ("answer", "Looking for the answer"),
}  # fmt: skip


def of_case(db: Session, matter_id: uuid.UUID) -> dict[str, Any]:
    now = m.now()
    busy = db.scalar(select(m.Job.id).where(m.Job.queue == "gpu", m.Job.status == "running", m.Job.matter_id.is_distinct_from(matter_id)).limit(1)) is not None
    J = m.Job
    jobs = list(db.scalars(select(J).where(J.matter_id == matter_id, J.kind.in_(("case.read", *STEPS)), J.status.in_(("queued", "running"))).order_by(J.priority, J.created_at)))
    running = any(j.status == "running" for j in jobs)
    items = [x for x in (_fetching(db, matter_id), _reading(db, matter_id, [j for j in jobs if j.kind == "case.read"], running, busy, now)) if x]
    for kind, (key, title) in STEPS.items():
        mine = [j for j in jobs if j.kind == kind]
        job = next((j for j in mine if j.status == "running"), None) or (mine[0] if mine else None) or db.scalar(
            select(J).where(J.matter_id == matter_id, J.kind == kind, J.status.in_(("succeeded", "dead", "failed")), J.finished_at > now - RECENT).order_by(J.finished_at.desc()).limit(1)
        )
        if job is not None and not (job.status == "succeeded" and {"skipped", "unavailable"} & set(job.result)):
            items.append(_step(db, job, key, title, running, busy, now))
    return {"active": any(x["state"] in ("running", "waiting") for x in items), "items": items}


def _item(key: str, title: str, state: str, text: str, **kw: Any) -> dict[str, Any]:
    return {"key": key, "title": title, "state": state, "text": text, "percent": None, "detail": None, "since": None, "minutes_left": None, "meeting_id": None, **kw}


def _why(job: m.Job, running: bool, busy: bool, now: datetime) -> str:
    if job.error and job.run_after > now:
        return job.error
    return "Waiting for the other AI work of this case" if running else "Waiting for AI work outside this case to finish" if busy else "Starts in a moment"


def _step(db: Session, job: m.Job, key: str, title: str, running: bool, busy: bool, now: datetime) -> dict[str, Any]:
    meeting = job.payload.get("meeting_id")
    if meeting is None and job.payload.get("run_id"):
        meeting = db.scalar(select(m.PreparationRun.meeting_id).where(m.PreparationRun.id == uuid.UUID(job.payload["run_id"])))
    about = {"meeting_id": meeting}
    if job.status == "succeeded":
        return _item(key, title, "done", "Finished", percent=100, **about)
    if job.status in ("dead", "failed"):
        return _item(key, title, "failed", job.error or "It stopped with a fault", **about)
    if job.status == "queued":
        return _item(key, title, "waiting", _why(job, running, busy, now), **about)
    step, steps = job.checkpoint.get("step"), job.checkpoint.get("steps")
    if not step or not steps or steps == 1:  # One part says nothing about how far it is.
        return _item(key, title, "running", "Working", since=job.started_at, **about)
    return _item(key, title, "running", f"Part {step} of {steps}", percent=int(100 * (step - 1) / steps), since=job.checkpoint.get("at") or job.started_at, **about)


def _fetching(db: Session, matter_id: uuid.UUID) -> dict[str, Any] | None:
    links = register.links_of(db, matter_id)
    n = db.scalar(select(func.count()).select_from(m.FolderItem).where(m.FolderItem.link_id.in_([x.id for x in links]), m.FolderItem.state == "waiting", m.FolderItem.attempts == 0)) or 0
    listing = any(x.listing for x in links)
    if not n and not listing:
        return None
    return _item("files", "Fetching files from Dropbox", "running", f"{n} {'file' if n == 1 else 'files'} to go" if n else "Looking for changes")


def _reading(db: Session, matter_id: uuid.UUID, jobs: list[m.Job], running: bool, busy: bool, now: datetime) -> dict[str, Any] | None:
    A, C = m.DocumentAnalysis, m.SourceChunk
    docs = {d.version.id: d for d in register.eligible(db, matter_id) if d.version}
    rows = list(db.scalars(select(A).where(A.matter_id == matter_id, A.prompt_version == register.PROMPT_VERSION, A.source_version_id.in_(docs))))
    if not rows:
        return None
    size: dict[uuid.UUID, int] = {v: int(n) for v, n in db.execute(select(C.source_version_id, func.sum(C.char_end - C.char_start)).where(C.source_version_id.in_(docs)).group_by(C.source_version_id)).tuples()}
    ended = [a for a in rows if a.status in ("done", "partial", "failed")]
    total = sum(size.get(a.source_version_id, 0) for a in rows)
    read = sum(size.get(a.source_version_id, 0) for a in ended) + sum(_part(db, a, size.get(a.source_version_id, 0)) for a in rows if a not in ended)
    recent = max((a.finished_at for a in ended if a.finished_at), default=None)
    title, count = "Reading the documents", f"{len(ended)} of {len(rows)} documents"
    if len(ended) == len(rows):
        return _item("reading", title, "done", count, percent=100) if recent and recent > now - RECENT else None
    # Never a full bar while something is left.
    shown: dict[str, Any] = {"percent": min(99, int(100 * read / total)) if total else None}
    job = next((j for j in jobs if j.status == "running"), None)
    if job is None:
        if jobs:
            return _item("reading", title, "waiting", count, detail=_why(jobs[0], running, busy, now), **shown)
        return _item("reading", title, "stopped", count, detail="Nothing is reading now. Choose Analyse what is left", **shown)
    now_reading = next((a for a in rows if str(a.id) == job.payload.get("analysis_id")), None)
    d, at = docs.get(now_reading.source_version_id) if now_reading else None, job.checkpoint
    detail = f"Now {d.reference} {d.title}" if d else None
    if detail and at.get("part") and at.get("parts", 0) > 1:
        detail += f", part {at['part']} of {at['parts']}"
    if detail and at.get("by"):
        detail += f", with {at['by']}"
    return _item("reading", title, "running", count, detail=detail, since=at.get("at") or job.started_at, minutes_left=_left(db, matter_id, total - read, at.get("by")), **shown)


def _part(db: Session, a: m.DocumentAnalysis, size: int) -> int:
    """How much of a document that is not finished was read."""
    C = m.SourceChunk
    if a.read_passages:
        return int(db.scalar(select(func.coalesce(func.sum(C.char_end - C.char_start), 0)).where(C.source_version_id == a.source_version_id, C.ordinal.in_(a.read_passages))) or 0)
    return size * a.parts_done // a.parts if a.parts and a.read_passages is None else 0


def _left(db: Session, matter_id: uuid.UUID, letters: int, by: str | None) -> int | None:
    """From the last parts that the same reader finished in this case. Nothing when none was timed yet."""
    J = m.Job
    done = [x["pace"] for x in db.scalars(select(J.checkpoint).where(J.matter_id == matter_id, J.kind == "case.read", J.heartbeat_at.is_not(None)).order_by(J.heartbeat_at.desc()).limit(20)) if x.get("pace") and x["pace"]["by"] == by]
    seconds, chars = sum(x["seconds"] for x in done), sum(x["chars"] for x in done)
    return max(1, round(letters * seconds / chars / 60)) if chars else None
