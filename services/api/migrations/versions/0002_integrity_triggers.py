"""Append-only audit, immutable evidence, protected transcripts and template versions."""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE FUNCTION stratum_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      -- Approved retention purges set this for their own transaction. The audit log has no such exemption.
      IF TG_TABLE_NAME <> 'audit_events' AND TG_OP = 'DELETE' AND current_setting('stratum.purge', true) = 'on' THEN
        RETURN OLD;
      END IF;
      RAISE EXCEPTION '% rows are append-only', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
    END $$""")
    for table in ("audit_events", "document_versions", "settlement_calculations", "negotiation_entries"):
        op.execute(f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION stratum_append_only()")
    op.execute("CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events FOR EACH STATEMENT EXECUTE FUNCTION stratum_append_only()")

    op.execute("""
    CREATE FUNCTION stratum_source_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN
        IF current_setting('stratum.purge', true) = 'on' THEN RETURN OLD; END IF;
        RAISE EXCEPTION 'source versions cannot be deleted' USING ERRCODE = 'restrict_violation';
      END IF;
      IF (NEW.id, NEW.source_id, NEW.number, NEW.sha256, NEW.pointer, NEW.size, NEW.filename, NEW.revision, NEW.retrieved_at)
         IS DISTINCT FROM
         (OLD.id, OLD.source_id, OLD.number, OLD.sha256, OLD.pointer, OLD.size, OLD.filename, OLD.revision, OLD.retrieved_at) THEN
        RAISE EXCEPTION 'original evidence is immutable' USING ERRCODE = 'restrict_violation';
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("CREATE TRIGGER source_versions_guard BEFORE UPDATE OR DELETE ON source_versions FOR EACH ROW EXECUTE FUNCTION stratum_source_version_guard()")

    op.execute("""
    CREATE FUNCTION stratum_text_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN
        IF current_setting('stratum.purge', true) = 'on' THEN RETURN OLD; END IF;
        RAISE EXCEPTION '% rows cannot be deleted', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
      END IF;
      IF NEW.text IS DISTINCT FROM OLD.text THEN
        RAISE EXCEPTION '% text is immutable; add a new version', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
      END IF;
      RETURN NEW;
    END $$""")
    for table in ("transcript_segments", "chronology_events", "legal_versions"):
        op.execute(f"CREATE TRIGGER {table}_guard BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION stratum_text_guard()")

    op.execute("""
    CREATE FUNCTION stratum_template_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF (OLD.used_at IS NOT NULL OR OLD.status <> 'draft')
         AND (NEW.content, NEW.variables, NEW.docx_version_id) IS DISTINCT FROM (OLD.content, OLD.variables, OLD.docx_version_id) THEN
        RAISE EXCEPTION 'approved or used template versions are immutable' USING ERRCODE = 'restrict_violation';
      END IF;
      RETURN NEW;
    END $$""")
    op.execute("CREATE TRIGGER template_versions_guard BEFORE UPDATE ON template_versions FOR EACH ROW EXECUTE FUNCTION stratum_template_guard()")


def downgrade() -> None:
    for table in ("audit_events", "document_versions", "settlement_calculations", "negotiation_entries"):
        op.execute(f"DROP TRIGGER {table}_append_only ON {table}")
    op.execute("DROP TRIGGER audit_events_no_truncate ON audit_events")
    op.execute("DROP TRIGGER source_versions_guard ON source_versions")
    for table in ("transcript_segments", "chronology_events", "legal_versions"):
        op.execute(f"DROP TRIGGER {table}_guard ON {table}")
    op.execute("DROP TRIGGER template_versions_guard ON template_versions")
    for fn in ("append_only", "source_version_guard", "text_guard", "template_guard"):
        op.execute(f"DROP FUNCTION stratum_{fn}()")
