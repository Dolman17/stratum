"""Who reads the documents of a case and writes the questions: Claude, when the owner approved it with the hearing, or the model on this server.

Both get the same task and give the same kind of answer, and every quotation is checked against the document afterwards. For Claude the names
are replaced first, and the name of the person the hearing is about is looked for again in the finished text just before it is sent."""

from __future__ import annotations

import json
import time
import uuid
from decimal import Decimal
from typing import Any, Literal

import jsonschema
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..ai import local, ollama, providers, registry, runner
from ..ai.keep_out import Hider, restore
from ..crypto import encrypt_json
from ..errors import ApiError
from ..jobs import Permanent
from . import hearing_claude, hearing_settings

Kind = Literal["hearing_read", "hearing_script", "hearing_policies"]
READ: Kind = "hearing_read"
WRITE: Kind = "hearing_script"
POLICIES: Kind = "hearing_policies"
PART = 18_000  # Characters for one request to Claude. The model on this server takes half of that.
WAITS = (3, 10)  # Seconds, when the provider is busy.
MATERIAL = "=== Material ==="
Passage = tuple[str, str, str]  # Reference, title and text.
STAND_INS = "Text such as [EMPLOYEE_1] or [PERSON_2] stands for a name. Keep it exactly as it is, also inside a quotation. [EMPLOYEE_1] is the person the hearing is about."


class Stopped(Exception):
    """Claude cannot go on with this now. The reason is written for people."""


class Reader:
    """Opened for one job. When Claude has to stop, the model on this server goes on with the rest, if it is allowed and there."""

    def __init__(self, db: Session, matter_id: uuid.UUID | None, meeting_id: uuid.UUID | None = None):
        self.matter_id, self.meeting_id = matter_id, meeting_id
        self.claude = hearing_claude.reading(db, matter_id, meeting_id) is not None if matter_id else False
        self.stopped: str | None = None
        self.may = hearing_settings.load(db).use_local_ai
        self.used: dict[str, None] = {}
        self.hider: Hider | None = None

    def why_not(self, db: Session) -> str | None:
        """Empty when something can read now."""
        return None if self.claude else self.stopped or "Local AI is switched off in Settings" if not self.may else local.ready(db)

    @property
    def size(self) -> int:
        return PART if self.claude else local.PART

    @property
    def name(self) -> str:
        return " and ".join(self.used)[:100] or ("Claude" if self.claude else "the local model")

    def ask(self, db: Session, holder: str, kind: Kind, task: str, header: str, passages: list[Passage], schema: dict[str, Any], **about: Any) -> dict[str, Any] | None:
        """The checked answer, or None when there was no usable one. Raises ``local.NotReady`` when nobody can read it now."""
        if self.claude:
            try:
                return self._claude(db, kind, task, header, passages, schema, about)
            except Stopped as exc:
                db.rollback()
                self.claude, self.stopped = False, str(exc)
        if not self.may:
            raise local.NotReady(self.stopped or "Local AI is switched off in Settings")
        model = local.choose(db)
        self.used[model.name] = None
        out = None
        for part in _halves(passages):
            body = f"{header}\n\n" + "\n\n".join(local.quoted(*p) for p in part)
            data = local.ask(db, holder, model, task, body, schema)
            out = data if out is None else _join(out, data) if data is not None else out
            if data is None:
                return None
        return out

    def _claude(self, db: Session, kind: str, task: str, header: str, passages: list[Passage], schema: dict[str, Any], about: dict[str, Any]) -> dict[str, Any] | None:
        assert self.matter_id is not None
        found = hearing_claude.reading(db, self.matter_id, self.meeting_id)  # Again before every request: it may have been withdrawn.
        if found is None:
            raise Stopped("Claude is not approved for this case any more")
        plan, meeting, approval = found
        matter = db.get(m.Matter, self.matter_id)
        assert matter is not None and approval.approver_id is not None
        if self.hider is None:
            self.hider = Hider(hearing_claude.subject(db, matter.id, plan), hearing_claude.names(db, matter))
        hide = self.hider
        body = f"{hide(header)}\n\n" + "\n\n".join(local.quoted(ref, hide(title), hide(text)) for ref, title, text in passages)
        fixed = f"{task}\n\n{STAND_INS}\n\nReply only with JSON matching this schema:\n{json.dumps(schema, separators=(',', ':'))}\n\n{MATERIAL}\n"
        room = Decimal(approval.summary["most"]) - hearing_claude.spent(db, meeting.id)
        ai = m.AiJob(user_id=approval.approver_id, client_id=meeting.client_id, matter_id=matter.id, task=kind, mode="hearing_assistant", instruction="", provider=hearing_claude.PROVIDER, redact=True, cost_cap=max(room, Decimal(0)),
                     route_reason="Approved with the hearing", target={"kind": "hearing", "meeting_id": str(meeting.id), **about})  # fmt: skip
        db.add(ai)
        db.flush()
        try:
            text = self._send(db, ai, approval.id, fixed, hide.again(body))
        except ApiError as exc:
            _close(db, ai.id, exc.message)
            raise Stopped("The amount you approved for this hearing is used up" if exc.code == "over_task_cap" and room < Decimal(registry.budget(db)["per_task_cap"]) else exc.message) from exc
        except Permanent as exc:  # Declined or cut off. The rest may still work.
            _close(db, ai.id, str(exc))
            return None
        try:
            data = ollama.parse_json(text)
            jsonschema.validate(data, schema)
        except (ValueError, jsonschema.ValidationError):
            _close(db, ai.id, "The answer did not have the required form")
            return None
        _close(db, ai.id, None)
        return restore(data, hide, {ref: text for ref, _, text in passages})

    def _send(self, db: Session, ai: m.AiJob, approval_id: uuid.UUID, fixed: str, body: str) -> str:
        """The last look at the text, then the request. Waits a little when the provider is busy."""
        assert self.hider is not None
        if self.hider.guard.found(body):  # Cannot happen after ``again``. If it ever does, nothing goes out.
            raise Permanent("The name could not be replaced with certainty")
        id_ = ai.id
        for wait in (*WAITS, None):
            row = db.get(m.AiJob, id_, populate_existing=True)
            assert row is not None
            row.redaction_map = encrypt_json(self.hider.map)
            try:
                runner.refresh(db, row, fixed + body)
                row.sensitivity, row.approval_id = runner.sensitivity([body]), approval_id
                name, text = runner.send(db, row)
                self.used[f"Claude ({name})"] = None
                return text
            except providers.Busy as exc:
                db.rollback()
                if exc.unknown or wait is None:
                    _close(db, id_, str(exc), unknown=exc.unknown)
                    raise Stopped(str(exc)) from exc
                time.sleep(wait)
            except ollama.ModelError as exc:
                db.rollback()
                _close(db, id_, str(exc))
                raise Stopped(str(exc)) from exc
        raise AssertionError


def _close(db: Session, id_: uuid.UUID, why: str | None, unknown: bool = False) -> None:
    db.rollback()
    row = db.get(m.AiJob, id_, populate_existing=True)
    if row is not None:
        row.status, row.error = ("failed", why[:500]) if why else ("completed", None)
        if unknown:  # It may have been charged, so its highest cost counts.
            row.target = {**row.target, "unknown_cost": True}
    db.commit()


def tidy(db: Session, matter_id: uuid.UUID) -> None:
    """Requests of a worker that died. Only one job of this kind runs at a time, so none can still be under way."""
    A = m.AiJob
    for row in db.scalars(select(A).where(A.matter_id == matter_id, A.task.in_((READ, WRITE, POLICIES)), A.status == "running")):
        row.status, row.error, row.target = "failed", "Interrupted. It may have been charged", {**row.target, "unknown_cost": True}
    db.commit()


def _halves(passages: list[Passage]) -> list[list[Passage]]:
    out: list[list[Passage]] = [[]]
    size = 0
    for p in passages:
        if out[-1] and size + len(p[2]) > local.PART:
            out.append([])
            size = 0
        out[-1].append(p)
        size += len(p[2])
    return out


def _join(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    out = dict(a)
    for k, v in b.items():
        out[k] = [*a.get(k, []), *v] if isinstance(v, list) else a.get(k) if a.get(k) not in (None, "", "unknown") else v
    return out

