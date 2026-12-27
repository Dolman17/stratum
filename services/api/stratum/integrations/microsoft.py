"""Microsoft Graph for Teams transcripts. Access depends on the organiser and on tenant policy."""

from __future__ import annotations

from typing import Any

from ..connections import oauth_client
from .base import Api, OAuth

GRAPH = "https://graph.microsoft.com/v1.0"
MEETINGS = "OnlineMeetings.Read"
TRANSCRIPTS = "OnlineMeetingTranscript.Read.All"


def oauth() -> OAuth:
    root = f"https://login.microsoftonline.com/{oauth_client("microsoft").tenant}/oauth2/v2.0"
    return OAuth(
        "microsoft", "Microsoft Teams", f"{root}/authorize", f"{root}/token",
        {"read": ["offline_access", "User.Read", MEETINGS, TRANSCRIPTS]}, {}, {"meetings_read": MEETINGS, "transcripts_read": TRANSCRIPTS},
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
