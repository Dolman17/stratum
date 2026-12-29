"""Microsoft Graph. Teams transcripts need a work account and depend on the organiser and on tenant policy.

Calendars of personal accounts use an application of their own, because personal accounts cannot be granted the Teams permissions."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from .. import models as m
from ..connections import PERSONAL_CALENDAR, oauth_client
from .base import Api, OAuth, ProviderError

GRAPH = "https://graph.microsoft.com/v1.0"
MEETINGS = "OnlineMeetings.Read"
TRANSCRIPTS = "OnlineMeetingTranscript.Read.All"
CALENDARS = "Calendars.Read"


def oauth() -> OAuth:
    root = f"https://login.microsoftonline.com/{oauth_client("microsoft").tenant}/oauth2/v2.0"
    return OAuth(
        "microsoft", "Microsoft Teams", f"{root}/authorize", f"{root}/token",
        {"read": ["offline_access", "User.Read", MEETINGS, TRANSCRIPTS]}, {}, {"meetings_read": MEETINGS, "transcripts_read": TRANSCRIPTS},
    )  # fmt: skip


def calendar_oauth() -> OAuth:
    root = "https://login.microsoftonline.com/consumers/oauth2/v2.0"
    return OAuth(
        "microsoft", "Microsoft calendar (personal)", f"{root}/authorize", f"{root}/token",
        {"calendar": ["offline_access", "User.Read", CALENDARS]}, {}, {"calendar_read": CALENDARS, "calendar_list": CALENDARS}, PERSONAL_CALENDAR,
    )  # fmt: skip


def identity(api: Api) -> str:
    me = api.get(f"{GRAPH}/me")
    return (me.get("mail") or me["userPrincipalName"]).lower()


def find_meeting(api: Api, join_url: str) -> str | None:
    """Only finds meetings that the signed-in account organised or may read. Guests normally cannot."""
    quoted = join_url.replace("'", "''")
    found = api.get(f"{GRAPH}/me/onlineMeetings", **{"$filter": f"JoinWebUrl eq '{quoted}'"}).get("value", [])
    return found[0]["id"] if found else None


def transcripts(api: Api, meeting_id: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    url: str | None = f"{GRAPH}/me/onlineMeetings/{meeting_id}/transcripts"
    while url:
        data = api.get(url)
        out += data.get("value", [])
        url = data.get("@odata.nextLink")
        if url and not url.startswith("https://graph.microsoft.com/"):
            break
    return out


def transcript_vtt(api: Api, meeting_id: str, transcript_id: str) -> bytes:
    return api.request("GET", f"{GRAPH}/me/onlineMeetings/{meeting_id}/transcripts/{transcript_id}/content", params={"$format": "text/vtt"}, timeout=120).content


def _pages(api: Api, url: str, headers: dict[str, str] | None = None, **params: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    more: str | None = url
    while more:
        if not more.startswith("https://graph.microsoft.com/"):
            raise ProviderError("Microsoft sent an unexpected address for the rest of the list, so nothing was changed")
        data = api.request("GET", more, headers=headers, params=params or None).json()
        out += data["value"]
        more, params = data.get("@odata.nextLink"), {}  # The link carries the parameters itself.
    return out


def calendars(api: Api) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in _pages(api, f"{GRAPH}/me/calendars", None, **{"$top": 100}):
        owner = ((c.get("owner") or {}).get("address") or "").lower()
        mine = not owner or owner == api.account.external_account
        out.append({"external_id": c["id"], "name": (c.get("name") or "Calendar")[:500], "colour": c.get("hexColor") or None, "timezone": None,
                    "access": ("owner" if mine else "writer") if c.get("canEdit") else "reader", "is_primary": bool(c.get("isDefaultCalendar"))})  # fmt: skip
    return out


# --- Events -----------------------------------------------------------------------------------------------------
# Without the first, an event gets another ID when it moves to another folder.
PREFER = {"Prefer": 'IdType="ImmutableId", outlook.timezone="UTC", outlook.body-content-type="text"'}
FIELDS = "id,iCalUId,changeKey,subject,body,start,end,isAllDay,isCancelled,originalStart,originalStartTimeZone,location,showAs,sensitivity,responseStatus,organizer,attendees,onlineMeeting,seriesMasterId"
LONDON = ZoneInfo("Europe/London")
AVAILABILITY = {"free": "free", "tentative": "tentative", "oof": "out_of_office", "workingElsewhere": "working_elsewhere"}
RESPONSES = {"organizer": "accepted", "accepted": "accepted", "tentativelyAccepted": "tentative", "declined": "declined", "notResponded": "needs_action"}


def _instant(text: str) -> datetime:
    """UTC, as asked for in PREFER. Microsoft writes seven decimals, and Python reads six."""
    return datetime.fromisoformat(text.rstrip("Z")[:19]).replace(tzinfo=UTC)


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=LONDON)


def _address(value: dict[str, Any] | None) -> str | None:
    return ((value or {}).get("emailAddress") or {}).get("address")


def parse_event(e: dict[str, Any]) -> dict[str, Any]:
    starts, ends = _instant(e["start"]["dateTime"]), _instant(e["end"]["dateTime"])
    original = _instant(e["originalStart"]) if e.get("originalStart") else None
    all_day = bool(e.get("isAllDay"))
    days = (starts.date(), ends.date()) if all_day else (None, None)
    if all_day:
        starts, ends, original = _midnight(starts.date()), _midnight(ends.date()), _midnight(original.date()) if original else None
    return {
        "external_id": e["id"], "recurring_event_id": e.get("seriesMasterId"), "title": (e.get("subject") or "(no title)")[:500], "starts_at": starts, "ends_at": ends,
        "timezone": "UTC" if e.get("originalStartTimeZone") == "UTC" else "Europe/London", "all_day": all_day, "organiser": _address(e.get("organizer")),
        "attendees": [a.lower() for a in map(_address, e.get("attendees") or []) if a][:200], "join_url": ((e.get("onlineMeeting") or {}).get("joinUrl") or "")[:2000] or None,
        "status": "cancelled" if e.get("isCancelled") else "tentative" if e.get("showAs") == "tentative" else "confirmed",
        "ical_uid": e.get("iCalUId"), "original_start": original, "change_version": e.get("changeKey"), "start_date": days[0], "end_date": days[1],
        "availability": AVAILABILITY.get(e.get("showAs", ""), "busy"), "visibility": "private" if e.get("sensitivity") in ("personal", "private", "confidential") else "default",
        "my_response": RESPONSES.get((e.get("responseStatus") or {}).get("response", "")), "location": ((e.get("location") or {}).get("displayName") or "")[:1000] or None,
        "description": ((e.get("body") or {}).get("content") or "").strip()[:20_000] or None,
    }  # fmt: skip


def _calendar(calendar: m.Calendar) -> str:
    return f"{GRAPH}/me/calendars/{quote(calendar.external_id, safe='')}"


def events(api: Api, calendar: m.Calendar, cursor: str | None, start: datetime, end: datetime) -> tuple[list[dict[str, Any]], str | None]:
    """Always the whole window, so there is no cursor: a list of changes leaves out most details of repeated events."""
    rows = _pages(api, f"{_calendar(calendar)}/calendarView", PREFER, startDateTime=start.isoformat(), endDateTime=end.isoformat(), **{"$top": 100, "$select": FIELDS})
    return [parse_event(e) for e in rows], None


def event(api: Api, calendar: m.Calendar, external_id: str) -> dict[str, Any]:
    return parse_event(api.request("GET", f"{_calendar(calendar)}/events/{quote(external_id, safe='')}", headers=PREFER, params={"$select": FIELDS}).json())
