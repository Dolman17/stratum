from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from .models import LiveEvent


def emit(db: Session, topic: str, data: dict[str, Any], client_id: uuid.UUID | None = None, matter_id: uuid.UUID | None = None) -> None:
    """Queue a live event in the caller's transaction. ``data`` holds identifiers and states, not content."""
    db.add(LiveEvent(topic=topic, data=data, client_id=client_id, matter_id=matter_id))
