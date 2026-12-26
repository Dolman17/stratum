from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime, Enum, ForeignKey, ForeignKeyConstraint, Integer, MetaData, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s",
    "pk": "pk_%(table_name)s",
}


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
        list[str]: JSONB,
    }


class Row(Base):
    __abstract__ = True
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(default=now)


class Editable(Row):
    """Operational record: optimistic version and soft archive."""

    __abstract__ = True
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)
    version: Mapped[int] = mapped_column(Integer, default=1)
    archived_at: Mapped[datetime | None]

    @declared_attr.directive
    def __mapper_args__(cls) -> dict[str, Any]:
        return {"version_id_col": cls.version}


def choice(name: str, *values: str, default: str | None = None, nullable: bool = False, index: bool = False):
    """A text column with a CHECK constraint, so the allowed values appear in the database and API schema."""
    return mapped_column(
        Enum(*values, name=name, native_enum=False, create_constraint=True, length=40, validate_strings=True),
        default=default,
        nullable=nullable,
        index=index,
    )


def client_id(nullable: bool = False):
    return mapped_column(ForeignKey("clients.id"), nullable=nullable, index=True)


def matter_id(nullable: bool = True):
    return mapped_column(nullable=nullable, index=True)


def same_client(column: str, table: str) -> ForeignKeyConstraint:
    """Composite key: the referenced row must belong to the same client."""
    return ForeignKeyConstraint([column, "client_id"], [f"{table}.id", f"{table}.client_id"])


def same_matter(column: str, table: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint([column, "matter_id"], [f"{table}.id", f"{table}.matter_id"])


def owned_key() -> UniqueConstraint:
    return UniqueConstraint("id", "client_id")


def matter_key() -> UniqueConstraint:
    return UniqueConstraint("id", "matter_id")


def user_fk(nullable: bool = True, index: bool = False):
    return mapped_column(ForeignKey("users.id"), nullable=nullable, index=index)
