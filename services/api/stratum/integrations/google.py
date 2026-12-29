"""Gmail and Google Calendar. Read and send permissions are granted separately."""

from __future__ import annotations

import base64
from datetime import date, datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .. import models as m
from ..converter.core import html_text
from .base import Api, Conflict, CursorExpired, NotFound, OAuth

READ = "https://www.googleapis.com/auth/gmail.readonly"
SEND = "https://www.googleapis.com/auth/gmail.send"
CALENDAR = "https://www.googleapis.com/auth/calendar.events.readonly"
CALENDAR_LISTS = "https://www.googleapis.com/auth/calendar.calendarlist.readonly"
CALENDAR_WRITE = "https://www.googleapis.com/auth/calendar.events.owned"  # Only calendars that the account owns.
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
LISTS = "https://www.googleapis.com/calendar/v3/users/me/calendarList"
CALENDARS = "https://www.googleapis.com/calendar/v3/calendars"

OAUTH = OAuth(
    "google", "Google Workspace", "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token",
    {"read": [READ, CALENDAR], "send": [SEND], "calendar": [CALENDAR, CALENDAR_LISTS], "calendar_write": [CALENDAR, CALENDAR_LISTS, CALENDAR_WRITE]},
    {"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"},
    {"mail_read": READ, "mail_send": SEND, "calendar_read": CALENDAR, "calendar_list": CALENDAR_LISTS, "calendar_write": CALENDAR_WRITE},
)  # fmt: skip


def identity(api: Api) -> str:
    can = api.account.capabilities or {}
    if can.get("calendar_list") and not can.get("mail_read"):  # Without Gmail permission. The primary calendar's ID is the account's address.
        return api.get(f"{LISTS}/primary")["id"].lower()
    return api.get(f"{GMAIL}/profile")["emailAddress"].lower()


def message_ids(api: Api, days: int, labels: list[str], limit: int) -> tuple[list[str], str]:
    """Bounded first sync. The cursor is read before listing, so nothing that arrives meanwhile is missed."""
    history = str(api.get(f"{GMAIL}/profile")["historyId"])
    out: list[str] = []
    page = None
    while len(out) < limit:
        data = api.get(f"{GMAIL}/messages", q=f"newer_than:{days}d -in:drafts -in:spam -in:trash", labelIds=labels or None, maxResults=100, pageToken=page)
        out += [x["id"] for x in data.get("messages", [])]
        page = data.get("nextPageToken")
        if not page:
            break
    return out[:limit], history


def changes(api: Api, cursor: str, labels: list[str]) -> tuple[list[str], str]:
    out: list[str] = []
    page, latest = None, cursor
    while True:
        try:
            data = api.get(f"{GMAIL}/history", startHistoryId=cursor, historyTypes="messageAdded", pageToken=page)
        except NotFound as exc:
            raise CursorExpired("Gmail no longer has this sync position") from exc
        for entry in data.get("history", []):
            for added in entry.get("messagesAdded", []):
                msg = added["message"]
                tags = set(msg.get("labelIds", []))
                if tags & {"DRAFT", "SPAM", "TRASH"} or (labels and not tags & set(labels)):
                    continue
                out.append(msg["id"])
        latest = str(data.get("historyId", latest))
        page = data.get("nextPageToken")
        if not page:
            return list(dict.fromkeys(out)), latest


def raw_message(api: Api, message_id: str) -> dict[str, Any]:
    data = api.get(f"{GMAIL}/messages/{message_id}", format="raw")
    raw = data["raw"]
    return {
        "id": data["id"], "thread_id": data["threadId"], "labels": data.get("labelIds", []), "internal_date": int(data["internalDate"]) / 1000,
        "raw": base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)),
    }  # fmt: skip


def send(api: Api, raw: bytes, thread_id: str | None) -> dict[str, Any]:
    body: dict[str, Any] = {"raw": base64.urlsafe_b64encode(raw).decode()}
    if thread_id:
        body["threadId"] = thread_id
    return api.post(f"{GMAIL}/messages/send", body, mutating=True)


def find_sent(api: Api, rfc_id: str) -> str | None:
    found = api.get(f"{GMAIL}/messages", q=f"rfc822msgid:{rfc_id.strip('<>')} in:sent").get("messages", [])
    return found[0]["id"] if found else None


ACCESS = {"owner": "owner", "writer": "writer", "reader": "reader"}


def calendars(api: Api) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    page = None
    while True:
        data = api.get(LISTS, maxResults=250, pageToken=page)
        out += [
            {"external_id": c["id"], "name": (c.get("summaryOverride") or c.get("summary") or c["id"])[:500], "colour": c.get("backgroundColor"), "timezone": c.get("timeZone"),
             "access": ACCESS.get(c.get("accessRole", ""), "free_busy"), "is_primary": bool(c.get("primary"))}
            for c in data.get("items", [])
        ]  # fmt: skip
        page = data.get("nextPageToken")
        if not page:
            return out


def _when(value: dict[str, Any], fallback: str) -> tuple[datetime, bool]:
    if "dateTime" in value:
        return datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00")), False
    try:
        zone = ZoneInfo(value.get("timeZone") or fallback)
    except ZoneInfoNotFoundError:
        zone = ZoneInfo("Europe/London")
    day = date.fromisoformat(value["date"])
    return datetime(day.year, day.month, day.day, tzinfo=zone), True


LABEL = "stratum"  # A private property, which guests do not get.
RESPONSES = {"needsAction": "needs_action", "accepted": "accepted", "tentative": "tentative", "declined": "declined"}


def parse_event(e: dict[str, Any], fallback: str = "Europe/London") -> dict[str, Any]:
    if e.get("status") == "cancelled" and "start" not in e:
        return {"external_id": e["id"], "status": "cancelled"}
    starts, all_day = _when(e["start"], fallback)
    ends, _ = _when(e.get("end", e["start"]), fallback)
    join = e.get("hangoutLink")
    for point in e.get("conferenceData", {}).get("entryPoints", []):
        if point.get("entryPointType") == "video":
            join = point.get("uri")
    if not join or "teams" not in join:
        import re

        found = re.search(r"https://teams\.(?:microsoft|live)\.com/[^\s<>\"']+", f"{e.get('location', '')} {e.get('description', '')}")
        join = found.group(0).rstrip(".,)") if found else join
    return {
        "external_id": e["id"], "recurring_event_id": e.get("recurringEventId"), "title": e.get("summary", "(no title)")[:500], "starts_at": starts,
        "ends_at": ends, "timezone": e["start"].get("timeZone") or fallback, "all_day": all_day, "organiser": (e.get("organizer") or {}).get("email"),
        "attendees": [a["email"].lower() for a in e.get("attendees", []) if a.get("email")][:200], "join_url": join,
        "status": e.get("status", "confirmed") if e.get("status") in ("confirmed", "tentative", "cancelled") else "confirmed",
        "ical_uid": e.get("iCalUID"), "original_start": _when(e["originalStartTime"], fallback)[0] if e.get("originalStartTime") else None, "change_version": e.get("etag"),
        "start_date": date.fromisoformat(e["start"]["date"]) if all_day else None, "end_date": date.fromisoformat(e.get("end", e["start"])["date"]) if all_day else None,
        "availability": "out_of_office" if e.get("eventType") == "outOfOffice" else "free" if e.get("transparency") == "transparent" else "busy",
        "visibility": {"public": "public", "private": "private", "confidential": "private"}.get(e.get("visibility", ""), "default"),
        "my_response": next((RESPONSES.get(a.get("responseStatus", "")) for a in e.get("attendees", []) if a.get("self")), None),
        "location": (e.get("location") or "")[:1000] or None, "description": html_text(e["description"])[:20_000] or None if e.get("description") else None,
        "is_organiser": bool((e.get("organizer") or {}).get("self")) if e.get("organizer") else None,
        "label": ((e.get("extendedProperties") or {}).get("private") or {}).get(LABEL),
    }  # fmt: skip


def _events(calendar: m.Calendar) -> str:
    return f"{CALENDARS}/{'primary' if calendar.is_primary else quote(calendar.external_id, safe='')}/events"


def events(api: Api, calendar: m.Calendar, cursor: str | None, start: datetime, end: datetime) -> tuple[list[dict[str, Any]], str | None]:
    """Recurring events arrive expanded, so moved and cancelled occurrences keep their own identity. With a cursor, only what has changed."""
    out: list[dict[str, Any]] = []
    page = None
    params: dict[str, Any] = {"singleEvents": "true", "maxResults": 250}
    params |= {"syncToken": cursor} if cursor else {"timeMin": start.isoformat(), "timeMax": end.isoformat()}
    while True:
        data = api.get(_events(calendar), pageToken=page, **params)
        out += [parse_event(e, data.get("timeZone", "Europe/London")) for e in data.get("items", [])]
        page = data.get("nextPageToken")
        if not page:
            return out, data.get("nextSyncToken")


def event(api: Api, calendar: m.Calendar, external_id: str) -> dict[str, Any]:
    return parse_event(api.get(f"{_events(calendar)}/{quote(external_id, safe='')}"), calendar.timezone or "Europe/London")


# --- Writing ----------------------------------------------------------------------------------------------------
def _body(fields: dict[str, Any], clear: bool) -> dict[str, Any]:
    """Only the given fields. ``clear`` removes the other way of writing a time, for an event that becomes all-day or stops being so."""
    names = {"title": "summary", "location": "location", "description": "description"}
    out: dict[str, Any] = {names[k]: v or "" for k, v in fields.items() if k in names}
    for key in ("start", "end"):
        if key in fields:
            other = ({"dateTime": None, "timeZone": None} if fields["all_day"] else {"date": None}) if clear else {}
            out[key] = {"date": fields[key], **other} if fields["all_day"] else {"dateTime": fields[key], "timeZone": "Europe/London", **other}
    if "availability" in fields:
        out["transparency"] = "transparent" if fields["availability"] == "free" else "opaque"
    if "private" in fields:
        out["visibility"] = "private" if fields["private"] else "default"
    return out


def written(api: Api, calendar: m.Calendar, external_id: str, label: str | None = None) -> dict[str, Any] | None:
    """The event as it is now, or nothing when it is not there."""
    try:
        return event(api, calendar, external_id)
    except (NotFound, CursorExpired):
        return None


def create(api: Api, calendar: m.Calendar, external_id: str, label: str, fields: dict[str, Any], quiet: bool) -> dict[str, Any]:
    body = {"id": external_id, **_body(fields, False), "extendedProperties": {"private": {LABEL: label}}, **({"reminders": {"useDefault": False}} if quiet else {})}
    try:
        reply = api.request("POST", _events(calendar), json=body, params={"sendUpdates": "none"}, mutating=True).json()
    except Conflict:  # The ID was chosen here, so an earlier attempt arrived after all.
        found = written(api, calendar, external_id)
        if found and found.get("label") == label:
            return found
        raise
    return parse_event(reply, calendar.timezone or "Europe/London")


def change(api: Api, calendar: m.Calendar, external_id: str, version: str, fields: dict[str, Any], guests: bool) -> dict[str, Any]:
    reply = api.request("PATCH", f"{_events(calendar)}/{quote(external_id, safe='')}", json=_body(fields, True), headers={"If-Match": version}, params={"sendUpdates": "all" if guests else "none"}, mutating=True)
    return parse_event(reply.json(), calendar.timezone or "Europe/London")


def remove(api: Api, calendar: m.Calendar, external_id: str, version: str, guests: bool) -> None:
    api.request("DELETE", f"{_events(calendar)}/{quote(external_id, safe='')}", headers={"If-Match": version}, params={"sendUpdates": "all" if guests else "none"}, mutating=True)
