"""UTC storage, Europe/London days. London days can last 23 or 25 hours."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..config import get_settings


def zone() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def today(at: datetime | None = None) -> date:
    return (at or datetime.now(UTC)).astimezone(zone()).date()


def day_bounds(day: date, days: int = 1) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(), zone()).astimezone(UTC)
    return start, datetime.combine(day + timedelta(days=days), time(), zone()).astimezone(UTC)
