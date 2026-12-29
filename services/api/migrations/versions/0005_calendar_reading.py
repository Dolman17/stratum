"""Events from any chosen calendar, with the details that synchronisation needs, and fingerprints of erased events.

Only additions, and one uniqueness rule that becomes narrower: an event ID is unique within a calendar, not an account.
The new columns are empty or have a default in the database, so the previous version can still write to these tables."""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

OLD, NEW = "uq_calendar_events_account_id_external_id", "uq_calendar_events_calendar_id_external_id"


def _choice(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=40)


def upgrade() -> None:
    op.add_column("calendars", sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("calendars", sa.Column("full_read_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "calendar_erasures",
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calendar_erasures")),
        sa.UniqueConstraint("key", name=op.f("uq_calendar_erasures_key")),
    )
    for column in (
        sa.Column("calendar_id", sa.Uuid(), nullable=True),
        sa.Column("ical_uid", sa.String(1000), nullable=True),
        sa.Column("original_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("change_version", sa.String(500), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=True),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("availability", _choice("calendar_availability", "free", "tentative", "busy", "out_of_office", "working_elsewhere"), nullable=False, server_default="busy"),
        sa.Column("visibility", _choice("calendar_visibility", "default", "public", "private"), nullable=False, server_default="default"),
        sa.Column("my_response", _choice("calendar_response", "needs_action", "accepted", "tentative", "declined"), nullable=True),
        sa.Column("location", sa.String(1000), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
    ):
        op.add_column("calendar_events", column)
    op.create_index(op.f("ix_calendar_events_ical_uid"), "calendar_events", ["ical_uid"])
    op.create_foreign_key(op.f("fk_calendar_events_calendar_id"), "calendar_events", "calendars", ["calendar_id"], ["id"])

    # Only the main Google calendar has been read so far. Record it where the list of calendars has not, and file its events there.
    op.execute("""
        INSERT INTO calendars (id, account_id, external_id, name, access, is_primary, is_read, created_at, updated_at, version)
        SELECT gen_random_uuid(), a.id, a.external_account, a.external_account, 'owner', true, true, now(), now(), 1 FROM integration_accounts a
        WHERE a.provider = 'google' AND EXISTS (SELECT 1 FROM calendar_events e WHERE e.account_id = a.id)
          AND NOT EXISTS (SELECT 1 FROM calendars c WHERE c.account_id = a.id AND c.is_primary)""")
    op.execute("UPDATE calendars c SET is_read = true FROM integration_accounts a WHERE a.id = c.account_id AND a.provider = 'google' AND c.is_primary")
    op.execute("UPDATE calendar_events e SET calendar_id = c.id FROM calendars c WHERE c.account_id = e.account_id AND c.is_primary AND c.is_read")
    op.drop_constraint(OLD, "calendar_events", type_="unique")
    op.create_unique_constraint(NEW, "calendar_events", ["calendar_id", "external_id"])


def downgrade() -> None:
    """Events of other calendars are removed, because the older version would mix them up. They can be read again. Meeting records stay."""
    others = """SELECT e.id FROM calendar_events e JOIN calendars c ON c.id = e.calendar_id JOIN integration_accounts a ON a.id = c.account_id
                WHERE NOT (c.is_primary AND a.provider = 'google')"""
    op.execute(f"UPDATE meetings SET calendar_event_id = NULL WHERE calendar_event_id IN ({others})")
    op.execute(f"DELETE FROM calendar_events WHERE id IN ({others})")
    op.drop_constraint(NEW, "calendar_events", type_="unique")
    op.create_unique_constraint(OLD, "calendar_events", ["account_id", "external_id"])
    op.drop_constraint(op.f("fk_calendar_events_calendar_id"), "calendar_events", type_="foreignkey")
    op.drop_index(op.f("ix_calendar_events_ical_uid"), "calendar_events")
    for column in ("calendar_id", "ical_uid", "original_start", "change_version", "start_date", "end_date", "availability", "visibility", "my_response", "location", "description"):
        op.drop_column("calendar_events", column)
    op.drop_table("calendar_erasures")
    op.drop_column("calendars", "full_read_at")
    op.drop_column("calendars", "is_read")
