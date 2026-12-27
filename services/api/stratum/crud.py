"""Typed list/create/read/update/archive endpoints built from the data model.

Schemas are generated from columns, so database checks, API validation and the OpenAPI contract cannot drift apart.
"""


import base64
import json
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, create_model
from sqlalchemy import Computed, Enum, LargeBinary, Numeric, String, and_, or_, select
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

from . import models as m
from .context import Context, Ctx
from .errors import ApiError, conflict, invalid

HIDDEN = {"pointer", "token", "verifier", "redaction_map", "password_hash", "embedding", "tsv"}
SYSTEM = {"id", "created_at", "updated_at", "version", "archived_at"}


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


def _type(column: Any, writing: bool) -> Any:
    t = column.type
    if isinstance(t, Enum):
        return Literal[tuple(t.enums)]
    if isinstance(t, JSONB):
        hint = column.default.arg if column.default is not None else None
        is_list = getattr(hint, "__name__", "") == "list"
        return list[Any] if is_list else dict[str, Any]
    python = t.python_type
    if python is datetime and writing:
        return AwareDatetime
    if python is str and writing:
        return Annotated[str, StringConstraints(strip_whitespace=True, max_length=t.length if isinstance(t, String) and t.length else 200_000)]
    if isinstance(t, Numeric) and writing and python is Decimal:
        return Annotated[Decimal, Field(max_digits=12, decimal_places=t.scale)]
    if python is int and writing:
        return Annotated[int, Field(ge=-(2**31), lt=2**31)]
    return python


def _string_lists(model: Any) -> set[str]:
    return {k for klass in model.__mro__ for k, v in getattr(klass, "__annotations__", {}).items() if "list[str]" in str(v)}


def read_schema(model: Any, exclude: Sequence[str] = (), extra: dict[str, Any] | None = None, name: str | None = None) -> type[BaseModel]:
    fields: dict[str, Any] = {}
    strings = _string_lists(model)
    for attr in model.__mapper__.column_attrs:
        column = attr.columns[0]
        if attr.key in HIDDEN or attr.key in exclude or isinstance(column.type, (LargeBinary, TSVECTOR)) or isinstance(column.server_default, Computed):
            continue
        python = list[str] if attr.key in strings else _type(column, False)
        fields[attr.key] = (python | None, None) if column.nullable else (python, ...)
    fields.update(extra or {})
    return create_model(name or model.__name__ + "Out", __config__=ConfigDict(from_attributes=True), **fields)


def write_schema(model: Any, names: Sequence[str], partial: bool, name: str | None = None) -> type[BaseModel]:
    fields: dict[str, Any] = {}
    strings = _string_lists(model)
    for key in names:
        column = model.__mapper__.column_attrs[key].columns[0]
        python = (
            list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]]
            if key in strings
            else _type(column, True)
        )
        required = not column.nullable and column.default is None and key not in ("client_id",)
        if column.nullable or key == "client_id":
            fields[key] = (python | None, None)
        elif required:
            field = Field(min_length=1) if column.type.python_type is str and not isinstance(column.type, Enum) else Field()
            fields[key] = (python | None, None) if partial else (Annotated[python, field], ...)
        else:
            fields[key] = (python | None, None)
    suffix = "Update" if partial else "Create"
    return create_model(name or model.__name__ + suffix, __config__=ConfigDict(extra="forbid"), **fields)


def encode_cursor(value: Any, id_: Any) -> str:
    return base64.urlsafe_b64encode(json.dumps([str(value), str(id_)]).encode()).decode()


def paginate(ctx: Ctx, stmt: Any, model: Any, column: Any, cursor: str | None, limit: int, descending: bool = True) -> tuple[list[Any], str | None]:
    if cursor:
        try:
            raw, raw_id = json.loads(base64.urlsafe_b64decode(cursor.encode()))
            python = column.type.python_type
            value = datetime.fromisoformat(raw) if python is datetime else date.fromisoformat(raw) if python is date else python(raw)
            id_ = uuid.UUID(raw_id)
        except Exception as exc:
            raise invalid("The page cursor is not valid", cursor="Invalid") from exc
        after = column < value if descending else column > value
        tie = model.id < id_ if descending else model.id > id_
        stmt = stmt.where(or_(after, and_(column == value, tie)))
    order = (column.desc(), model.id.desc()) if descending else (column, model.id)
    rows = list(ctx.db.scalars(stmt.order_by(*order).limit(limit + 1)))
    more = len(rows) > limit
    rows = rows[:limit]
    return rows, encode_cursor(getattr(rows[-1], column.key), rows[-1].id) if more else None


def check_version(obj: Any, if_match: str | None) -> None:
    if if_match is None:
        raise ApiError(422, "version_required", "Send the record version in If-Match", {"If-Match": "Required"})
    if if_match.strip().strip('W/"') != str(obj.version):
        raise conflict("version_conflict", "This record was changed elsewhere. Reload and try again")


IfMatch = Annotated[str | None, Header(alias="If-Match")]


@dataclass
class Resource:
    model: Any
    path: str
    create: Sequence[str]
    update: Sequence[str]
    filters: Sequence[str] = ()
    search: Sequence[str] = ()
    order: str = "created_at"
    descending: bool = True
    before_create: Callable[[Ctx, Any], None] | None = None
    after_create: Callable[[Ctx, Any], None] | None = None
    before_update: Callable[[Ctx, Any, dict[str, Any]], None] | None = None
    before_archive: Callable[[Ctx, Any], None] | None = None
    owner_only: bool = False
    creatable: bool = True

    def install(self, router: APIRouter) -> APIRouter:
        model, resource = self.model, self
        Out = read_schema(model)
        In = write_schema(model, self.create, False) if self.creatable else None
        Patch = write_schema(model, self.update, True)
        name = self.path.strip("/").replace("-", "_").replace("/", "_")
        tag: list[Any] = [self.path.strip("/").split("/")[0]]
        column = getattr(model, self.order)

        def guard(ctx: Ctx) -> None:
            if resource.owner_only:
                ctx.require_owner()

        def listing(request: Request, ctx: Context, cursor: str | None = None, limit: Annotated[int, Query(ge=1, le=200)] = 50, q: str | None = None, archived: bool = False):
            guard(ctx)
            stmt = ctx.scope(select(model), model)
            known = {"cursor", "limit", "q", "archived"}
            for key, value in request.query_params.multi_items():
                if key in known:
                    continue
                if key not in resource.filters:
                    raise invalid("That filter is not supported", **{key: "Unknown filter"})
                values: list[Any] = value.split(",")
                target = getattr(model, key)
                python = target.type.python_type
                try:
                    if python is uuid.UUID:
                        values = [uuid.UUID(v) for v in values]
                    elif python is bool:
                        values = [v == "true" for v in values]
                    elif isinstance(target.type, Enum) and set(values) - set(target.type.enums):
                        raise ValueError
                except ValueError as exc:
                    raise invalid("A filter value is not valid", **{key: "Invalid"}) from exc
                stmt = stmt.where(target.in_(values))
            if hasattr(model, "archived_at"):
                stmt = stmt.where(model.archived_at.is_not(None) if archived else model.archived_at.is_(None))
            if q and resource.search:
                like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                stmt = stmt.where(or_(*(getattr(model, s).ilike(like) for s in resource.search)))
            rows, following = paginate(ctx, stmt, model, column, cursor, limit, resource.descending)
            return {"items": rows, "next_cursor": following}

        router.add_api_route(self.path, listing, methods=["GET"], response_model=Page[Out],  # type: ignore[valid-type]
                             operation_id=f"list_{name}", tags=tag,
                             openapi_extra={"parameters": [{"name": f, "in": "query", "required": False, "schema": {"type": "string"}} for f in self.filters]})  # fmt: skip

        def read(id: uuid.UUID, ctx: Context):
            guard(ctx)
            return ctx.get(model, id)

        router.add_api_route(self.path + "/{id}", read, methods=["GET"], response_model=Out, operation_id=f"get_{name}", tags=tag)

        if In is not None:

            def create(body: In, ctx: Context):  # type: ignore[valid-type]
                guard(ctx)
                obj = model(**{k: v for k, v in body.model_dump().items() if v is not None})  # type: ignore[attr-defined]
                if "user_id" in model.__mapper__.column_attrs and getattr(obj, "user_id", None) is None:
                    obj.user_id = ctx.user.id
                if resource.before_create:
                    resource.before_create(ctx, obj)
                ctx.check_refs(obj)
                ctx.db.add(obj)
                ctx.db.flush()
                if resource.after_create:
                    resource.after_create(ctx, obj)
                ctx.audit(f"{name}.created", obj)
                ctx.db.commit()
                return obj

            router.add_api_route(self.path, create, methods=["POST"], status_code=201, response_model=Out, operation_id=f"create_{name}", tags=tag)

        def update(id: uuid.UUID, body: Patch, ctx: Context, if_match: IfMatch = None):  # type: ignore[valid-type]
            guard(ctx)
            obj = ctx.get(model, id, lock=True)
            check_version(obj, if_match)
            if obj.archived_at:
                raise conflict("archived", "Restore this record before editing it")
            changes = body.model_dump(exclude_unset=True)  # type: ignore[attr-defined]
            for key, value in changes.items():
                if value is None and not model.__mapper__.column_attrs[key].columns[0].nullable:
                    raise invalid("A required field is empty", **{key: "Required"})
            changes = {k: v for k, v in changes.items() if getattr(obj, k) != v}
            if resource.before_update:
                resource.before_update(ctx, obj, changes)
            for key, value in changes.items():
                setattr(obj, key, value)
            if changes:
                ctx.check_refs(obj)
                ctx.audit(f"{name}.updated", obj, details={"fields": sorted(changes)})
            ctx.db.commit()
            return obj

        router.add_api_route(self.path + "/{id}", update, methods=["PATCH"], response_model=Out, operation_id=f"update_{name}", tags=tag)

        def archive(id: uuid.UUID, ctx: Context, if_match: IfMatch = None, restore: bool = False):
            guard(ctx)
            obj = ctx.get(model, id, lock=True)
            check_version(obj, if_match)
            if resource.before_archive and not restore:
                resource.before_archive(ctx, obj)
            obj.archived_at = None if restore else m.now()
            ctx.audit(f"{name}.{'restored' if restore else 'archived'}", obj)
            ctx.db.commit()
            return obj

        router.add_api_route(self.path + "/{id}/archive", archive, methods=["POST"], response_model=Out, operation_id=f"archive_{name}", tags=tag)
        return router


def byte_range(header: str | None, size: int) -> tuple[int, int, int]:
    """Start, end and status for a download that may ask for one part of a file."""
    found = re.fullmatch(r"bytes=(\d*)-(\d*)", header or "")
    if not found or not any(found.groups()):
        return 0, size, 200
    a, b = found.groups()
    start = int(a) if a else max(0, size - int(b))
    end = min(size, int(b) + 1) if a and b else size
    if start >= size or start >= end:
        raise ApiError(416, "range", "That part of the file does not exist")
    return start, end, 206
