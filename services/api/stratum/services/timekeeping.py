from __future__ import annotations

import csv
import io
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select

from .. import models as m
from ..context import Ctx
from ..errors import conflict, invalid
from .clock import day_bounds, today, zone

CHARGEABLE_DEFAULT = {"meeting": True, "email": True, "admin": False}


def overlaps(ctx: Ctx, user_id: uuid.UUID, start: datetime, end: datetime, skip: uuid.UUID | None = None) -> list[m.TimeEntry]:
    T = m.TimeEntry
    return list(ctx.db.scalars(select(T).where(T.user_id == user_id, T.status == "approved", T.archived_at.is_(None), T.starts_at < end, T.ends_at > start, T.id != (skip or uuid.uuid4()))))


def check(ctx: Ctx, x: m.TimeEntry) -> None:
    if x.ends_at <= x.starts_at:
        raise invalid("The end is before the start", ends_at="Before the start")
    if x.ends_at - x.starts_at > timedelta(hours=24):
        raise invalid("One entry can cover up to 24 hours", ends_at="Too long")
    x.seconds = int((x.ends_at - x.starts_at).total_seconds())
    if x.status == "approved" and not (x.overlap_reason or "").strip():
        hit = overlaps(ctx, x.user_id, x.starts_at, x.ends_at, x.id)
        if hit:
            raise conflict("time_overlap", f"This overlaps {len(hit)} approved entr{'y' if len(hit) == 1 else 'ies'}. Change the times or give a reason")


def start(ctx: Ctx, values: dict[str, Any]) -> m.Timer:
    if running(ctx):
        raise conflict("timer_running", "Stop the current timer first")
    row = m.Timer(user_id=ctx.user.id, **values)
    ctx.check_refs(row)
    ctx.db.add(row)
    ctx.db.flush()
    return row


def running(ctx: Ctx) -> m.Timer | None:
    return ctx.db.scalar(select(m.Timer).where(m.Timer.user_id == ctx.user.id, m.Timer.stopped_at.is_(None)))


def stop(ctx: Ctx, overlap_reason: str | None = None) -> m.TimeEntry | None:
    timer = ctx.db.scalar(select(m.Timer).where(m.Timer.user_id == ctx.user.id, m.Timer.stopped_at.is_(None)).with_for_update())
    if timer is None:
        raise conflict("no_timer", "No timer is running")
    end = m.now()
    if (end - timer.started_at).total_seconds() < 1:
        timer.stopped_at = end
        return None
    entry = m.TimeEntry(client_id=timer.client_id, matter_id=timer.matter_id, user_id=ctx.user.id, starts_at=timer.started_at, ends_at=end, seconds=0, status="approved",
                        category=timer.category, chargeable=timer.chargeable, description=timer.description, origin="timer", overlap_reason=overlap_reason)  # fmt: skip
    if end - timer.started_at > timedelta(hours=24):
        raise conflict("timer_too_long", "This timer has run for over a day. Discard it and enter the time by hand")
    check(ctx, entry)
    ctx.db.add(entry)
    ctx.db.flush()
    timer.stopped_at, timer.time_entry_id = end, entry.id
    return entry


def suggest(ctx: Ctx, days: int = 7) -> list[m.TimeEntry]:
    """Propose entries from completed meetings and sent email. They count only after approval."""
    since = m.now() - timedelta(days=days)
    out = []

    def propose(ref: str, **values: Any) -> None:
        if ctx.db.scalar(select(m.TimeEntry.id).where(m.TimeEntry.origin_ref == ref)):
            return
        row = m.TimeEntry(user_id=ctx.user.id, origin="suggested", origin_ref=ref, status="suggested", seconds=int((values["ends_at"] - values["starts_at"]).total_seconds()), **values)
        ctx.db.add(row)
        out.append(row)

    for x in ctx.all(m.Meeting, m.Meeting.status == "completed", m.Meeting.starts_at >= since, m.Meeting.ends_at.is_not(None)):
        propose(f"meeting:{x.id}", client_id=x.client_id, matter_id=x.matter_id, starts_at=x.starts_at, ends_at=x.ends_at, category="meeting", chargeable=True, description=x.title[:500])
    for d in ctx.all(m.OutboundDraft, m.OutboundDraft.status == "sent", m.OutboundDraft.sent_at >= since):
        assert d.sent_at
        propose(f"email:{d.id}", client_id=d.client_id, matter_id=d.matter_id, starts_at=d.sent_at - timedelta(minutes=6), ends_at=d.sent_at, category="email", chargeable=True, description=f"Email: {d.subject}"[:500])
    ctx.db.flush()
    return out


def report(ctx: Ctx, start_day: date, end_day: date, client_id: uuid.UUID | None = None, matter_id: uuid.UUID | None = None) -> dict[str, Any]:
    a, b = day_bounds(start_day)[0], day_bounds(end_day)[1]
    where: list[Any] = [m.TimeEntry.status == "approved", m.TimeEntry.archived_at.is_(None), m.TimeEntry.starts_at >= a, m.TimeEntry.starts_at < b]
    if client_id:
        ctx.client(client_id)
        where.append(m.TimeEntry.client_id == client_id)
    if matter_id:
        ctx.get(m.Matter, matter_id)
        where.append(m.TimeEntry.matter_id == matter_id)
    rows = ctx.all(m.TimeEntry, *where, order=m.TimeEntry.starts_at, limit=20000)
    clients = {c.id: c.name for c in ctx.db.scalars(select(m.Client).where(m.Client.id.in_({r.client_id for r in rows})))} if rows else {}
    matters = {x.id: x.reference for x in ctx.db.scalars(select(m.Matter).where(m.Matter.id.in_({r.matter_id for r in rows if r.matter_id})))} if rows else {}
    entries: list[dict[str, Any]] = [
        {"id": str(r.id), "date": today(r.starts_at).isoformat(), "start": r.starts_at.astimezone(zone()).strftime("%H:%M"), "end": r.ends_at.astimezone(zone()).strftime("%H:%M"),
         "client": clients[r.client_id], "matter": matters.get(r.matter_id, "") if r.matter_id else "", "category": r.category, "chargeable": r.chargeable, "description": r.description,
         "seconds": r.seconds, "overlap_reason": r.overlap_reason or ""}
        for r in rows
    ]  # fmt: skip

    def group(key: str) -> list[dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for e in entries:
            g = out.setdefault(str(e[key]) or "No matter", {"name": str(e[key]) or "No matter", "chargeable": 0, "non_chargeable": 0})
            g["chargeable" if e["chargeable"] else "non_chargeable"] += e["seconds"]
        return sorted(out.values(), key=lambda g: g["name"])

    total = sum(e["seconds"] for e in entries)
    chargeable = sum(e["seconds"] for e in entries if e["chargeable"])
    return {"start": start_day.isoformat(), "end": end_day.isoformat(), "entries": entries, "total_seconds": total, "chargeable_seconds": chargeable, "non_chargeable_seconds": total - chargeable,
            "by_client": group("client"), "by_matter": group("matter"), "by_category": group("category"), "by_date": group("date")}  # fmt: skip


COLUMNS = [("date", "Date"), ("start", "Start"), ("end", "End"), ("client", "Client"), ("matter", "Matter"), ("category", "Category"), ("chargeable", "Chargeable"), ("description", "Description"), ("hours", "Hours"), ("overlap_reason", "Overlap reason")]


def safe_cell(value: Any) -> Any:
    """Text that starts like a formula is quoted, so opening the export cannot run it."""
    return "'" + value if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def _row(e: dict[str, Any]) -> list[Any]:
    e = {**e, "hours": round(e["seconds"] / 3600, 4), "chargeable": "Yes" if e["chargeable"] else "No"}
    return [safe_cell(e[k]) for k, _ in COLUMNS]


def to_csv(data: dict[str, Any]) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([h for _, h in COLUMNS])
    w.writerows(_row(e) for e in data["entries"])
    return out.getvalue().encode("utf-8-sig")


def to_xlsx(data: dict[str, Any]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Entries"
    sheet.append([h for _, h in COLUMNS])
    for e in data["entries"]:
        sheet.append(_row(e))
    last = len(data["entries"]) + 1
    summary = book.create_sheet("Summary")
    summary.append(["Period", f"{data['start']} to {data['end']}"])
    summary.append(["Total hours", f"=SUM(Entries!I2:I{max(last, 2)})"])
    summary.append(["Chargeable hours", f'=SUMIF(Entries!G2:G{max(last, 2)},"Yes",Entries!I2:I{max(last, 2)})'])
    summary.append(["Non-chargeable hours", "=B2-B3"])
    summary.append([])
    summary.append(["Client", "Chargeable hours", "Non-chargeable hours"])
    for g in data["by_client"]:
        summary.append([safe_cell(g["name"]), round(g["chargeable"] / 3600, 4), round(g["non_chargeable"] / 3600, 4)])
    for ws, widths in ((sheet, (12, 8, 8, 26, 16, 14, 12, 50, 10, 24)), (summary, (28, 24, 24))):
        for i, width in enumerate(widths):
            ws.column_dimensions["ABCDEFGHIJ"[i]].width = width
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for cell in summary[6]:
        cell.font = Font(bold=True)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
