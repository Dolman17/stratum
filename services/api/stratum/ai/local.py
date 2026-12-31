"""One question to the model on this server. There is no other route here: when it is not available, the caller is told so."""

from __future__ import annotations

import html
from typing import Any

import jsonschema
from sqlalchemy.orm import Session

from .. import models as m
from ..errors import ApiError
from . import gpu, ollama, prompts, registry

ROOM = 8192
PART = 9000  # Characters for one question to the model. Long documents take several, and every part is counted.


class NotReady(Exception):
    """The local model cannot be used now. Work goes on without it, or later."""


def choose(db: Session) -> m.AiModel:
    try:
        return registry.choose_local(db, ROOM)[0]
    except ApiError as exc:
        raise NotReady(exc.message) from exc


def ready(db: Session) -> str | None:
    """Empty when the local model can be used, otherwise why not."""
    try:
        choose(db)
        return None
    except NotReady as exc:
        return str(exc)


def quoted(id_: str, title: str, text: str) -> str:
    """Delimit untrusted text. Angle brackets are escaped, so content cannot close its own block."""
    return f'<source id="{id_}" title="{html.escape(title, quote=True)}">\n{html.escape(text, quote=False)}\n</source>'


def ask(db: Session, holder: str, model: m.AiModel, task: str, body: str, schema: dict[str, Any], limit: int = 1600) -> dict[str, Any] | None:
    """The checked answer, or None when the model twice gave something that does not fit. The database connection is free meanwhile."""
    name, context = model.name, min(model.context_tokens or ROOM, ROOM)
    system = f"{prompts.RULES}\n\n{prompts.MODES['hearing_assistant']}\n\n{task}"
    db.commit()
    with gpu.lease(db, holder, "language", name):
        for _ in range(2):
            try:
                reply = ollama.chat(name, system, body, schema, context, limit)
                data = ollama.parse_json(reply["text"])
                jsonschema.validate(data, schema)
                return data
            except (ValueError, jsonschema.ValidationError):
                continue
            except ollama.OutOfMemory as exc:
                raise NotReady("The local model did not fit in memory") from exc
            except ollama.ModelError as exc:
                raise NotReady(str(exc)) from exc
    return None
