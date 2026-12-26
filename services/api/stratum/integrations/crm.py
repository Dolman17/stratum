"""Boundary for a future CRM connection. No live sync exists; the capability is reported as unavailable."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

ConflictPolicy = Literal["stratum_wins", "crm_wins", "ask"]


@dataclass(frozen=True)
class FieldMapping:
    stratum_field: str
    crm_field: str
    direction: Literal["pull", "push", "both"]
    on_conflict: ConflictPolicy = "ask"


@dataclass(frozen=True)
class ExternalRecord:
    external_id: str
    kind: Literal["client", "contact"]
    fields: dict[str, Any]
    revision: str | None = None


class CrmAdapter(Protocol):
    name: str
    mappings: tuple[FieldMapping, ...]

    def pull(self, cursor: str | None) -> tuple[Iterable[ExternalRecord], str | None]: ...

    def push(self, record: ExternalRecord, approval_id: str) -> ExternalRecord: ...
