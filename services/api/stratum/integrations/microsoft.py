"""Microsoft Graph. Teams transcripts need a work account and depend on the organiser and on tenant policy.

Calendars of personal accounts use an application of their own, because personal accounts cannot be granted the Teams permissions."""

from __future__ import annotations

from typing import Any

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


def calendars(api: Api) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    url: str | None = f"{GRAPH}/me/calendars?$top=100"
    while url:
        if not url.startswith("https://graph.microsoft.com/"):
            raise ProviderError("Microsoft sent an unexpected address for the rest of the list, so nothing was changed")
        data = api.get(url)
        for c in data["value"]:
            owner = ((c.get("owner") or {}).get("address") or "").lower()
            mine = not owner or owner == api.account.external_account
            out.append({"external_id": c["id"], "name": (c.get("name") or "Calendar")[:500], "colour": c.get("hexColor") or None, "timezone": None,
                        "access": ("owner" if mine else "writer") if c.get("canEdit") else "reader", "is_primary": bool(c.get("isDefaultCalendar"))})  # fmt: skip
        url = data.get("@odata.nextLink")
    return out
