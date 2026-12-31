"""How Meetings & Hearings behaves. One row in the settings table, with safe values for everything that was never set."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from .. import models as m

KEY = "hearings"


class HearingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prepare_automatically: bool = True
    lead_hours: float = Field(6, ge=0.5, le=72)
    wait_minutes: int = Field(45, ge=5, le=240)  # How long a preparation may wait for files to be read.
    refresh_evidence: bool = True  # Suggest changes to a script when new evidence arrives.
    notify_ready: bool = True
    notify_attention: bool = True
    detect_transcripts: bool = True
    detailed_record: bool = True  # Build the question-by-question record when a transcript arrives.
    suggest_follow_ups: bool = True
    analyse_documents: bool = True
    use_local_ai: bool = True
    engine: Literal["local", "claude"] = "local"  # Who reads the documents and writes the script. Claude also needs the approval of each hearing.
    claude_full_max_cost: Decimal = Field(Decimal("1.00"), ge=Decimal("0.01"), le=Decimal("20"), max_digits=6, decimal_places=2)  # In pounds, for one hearing that Claude prepares.
    claude_review: bool = False  # Off until the owner turns it on. Each hearing still needs its own approval.
    claude_max_cost: Decimal = Field(Decimal("0.25"), ge=Decimal("0.01"), le=Decimal("10"), max_digits=6, decimal_places=2)  # In pounds, for one hearing.
    claude_health: bool = False  # Whether passages about health and other sensitive matters may be sent too.
    folder_interval_minutes: int = Field(5, ge=1, le=1440)
    folder_recursive: bool = True
    folder_exclusions: list[str] = Field(default_factory=list, max_length=50)  # Applied to every new link.


class HearingSettingsOut(HearingSettings):
    since: AwareDatetime | None = None


def load(db: Session) -> HearingSettingsOut:
    row = db.get(m.Setting, KEY)
    known = {k: v for k, v in (row.value if row else {}).items() if k in HearingSettingsOut.model_fields}
    return HearingSettingsOut(**known)


def save(db: Session, value: HearingSettings) -> HearingSettingsOut:
    from .ops import put_setting

    put_setting(db, KEY, {**value.model_dump(mode="json", exclude={"since"}), **_since(db)})
    db.flush()
    return load(db)


def _since(db: Session) -> dict[str, Any]:
    row = db.get(m.Setting, KEY)
    return {"since": row.value["since"]} if row and row.value.get("since") else {}


def started(db: Session, now: datetime) -> datetime:
    """When this release began to look after hearings. Meetings that were recorded before it are never prepared unasked."""
    from .ops import put_setting

    found = load(db).since
    if found is None:
        row = db.get(m.Setting, KEY)
        put_setting(db, KEY, {**(row.value if row else {}), "since": now.isoformat()})
        db.flush()
        found = now
    return found
