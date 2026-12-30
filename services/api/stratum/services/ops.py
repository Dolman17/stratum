"""Governance, health, retention, legal hold, backup and restore, and subject access."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess  # noqa: S404
import tarfile
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import String, cast, create_engine, delete, func, or_, select, text, true, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from .. import approvals, audit, crypto, storage
from .. import models as m
from ..config import get_settings
from ..context import Ctx
from ..db import outside
from ..errors import conflict
from ..jobs import Permanent, enqueue, heartbeat, job, set_purge_mode
from . import erase

GATES = {
    "authorisation": "Written authorisation for personal self-hosted processing", "roles": "Controller and processor roles, and contracts", "lawful_basis": "Lawful basis and special-category conditions",
    "dpia": "Data protection impact assessment", "recording_policy": "Recording policy and participant notice", "retention_schedule": "Retention schedule", "provider_approval": "External provider approval",
    "incident_response": "Incident response process", "subject_rights": "Data subject rights process", "disk_encryption": "Host disk encryption confirmed", "restore_drill": "Successful restore drill",
}  # fmt: skip


def governance(db: Session) -> dict[str, Any]:
    row = db.get(m.Setting, "governance")
    done = row.value.get("gates", {}) if row else {}
    return {"gates": [{"id": k, "label": v, **(done.get(k) or {"confirmed_at": None, "note": None})} for k, v in GATES.items()], "signed_off": all((done.get(k) or {}).get("confirmed_at") for k in GATES)}


def governance_signed_off(db: Session) -> bool:
    return governance(db)["signed_off"]


def put_setting(db: Session, key: str, value: dict[str, Any]) -> None:
    row = db.get(m.Setting, key)
    if row:
        row.value = value
    else:
        db.add(m.Setting(key=key, value=value))
    db.flush()


# --- Health -----------------------------------------------------------------------------------------------------
def system_status(db: Session) -> dict[str, Any]:
    import redis

    from .. import health
    from ..ai import gpu, ollama
    from ..ratelimit import client
    from . import ingestion

    s = get_settings()
    at = m.now()
    try:
        redis_ok = bool(client().ping())
    except redis.RedisError:
        redis_ok = False
    waiting = db.execute(select(m.Job.queue, func.count(), func.min(m.Job.run_after)).where(m.Job.status == "queued").group_by(m.Job.queue)).all()
    lease = db.get(m.GpuLease, gpu.NAME)
    gpu_enabled, card = health.card()
    disk = shutil.disk_usage(s.data_dir if s.data_dir.exists() else "/")
    used = db.scalar(select(func.coalesce(func.sum(m.SourceVersion.size), 0))) or 0
    recent = db.scalar(select(func.coalesce(func.sum(m.SourceVersion.size), 0)).where(m.SourceVersion.created_at > at - timedelta(days=30))) or 0
    tick = db.get(m.Setting, "scheduler")
    memory = {}
    try:
        memory = {k: int(v.split()[0]) // 1024 for k, v in (line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines()) if k in ("MemTotal", "MemAvailable")}
    except (OSError, ValueError):
        pass
    scanner = "not configured" if not s.clamav_host else "ready" if ingestion.scan_bytes(ingestion.bytes_io(b"stratum")) == "clean" else "not reachable"
    free_after = disk.free - s.min_free_disk_bytes
    return {
        "database": True, "redis": redis_ok, "ollama": ollama.available(), "scanner": scanner, "scan_policy": s.malware_scan,
        "models": [{"name": x["name"], "size": x.get("size")} for x in ollama.installed()], "loaded_models": [x["name"] for x in ollama.loaded()],
        "gpu": card, "gpu_enabled": gpu_enabled, "lease": {"workload": lease.workload, "model": lease.model, "held": bool(lease.holder), "expires_at": lease.expires_at} if lease else None,
        "queues": [{"queue": q, "waiting": n, "oldest_seconds": max(0, int((at - oldest).total_seconds()))} for q, n, oldest in waiting],
        "failed_jobs": db.scalar(select(func.count()).select_from(m.Job).where(m.Job.status == "dead")) or 0,
        "disk": {"free": disk.free, "total": disk.total, "evidence_bytes": int(used), "reserve": s.min_free_disk_bytes, "blocked": disk.free < s.min_free_disk_bytes,
                 "days_left": int(free_after / (recent / 30)) if recent and free_after > 0 else None},
        "memory_mib": {"total": memory.get("MemTotal"), "available": memory.get("MemAvailable")}, "load": list(os.getloadavg()),
        "scheduler_seen_at": tick.value.get("seen_at") if tick else None, "environment": s.environment,
    }  # fmt: skip


# --- Retention --------------------------------------------------------------------------------------------------
def held(db: Session) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    rows = db.scalars(select(m.LegalHold).where(m.LegalHold.released_at.is_(None), m.LegalHold.archived_at.is_(None))).all()
    return {r.client_id for r in rows if r.matter_id is None}, {r.matter_id for r in rows if r.matter_id}


def _matters_of(db: Session, source: m.Source) -> set[uuid.UUID]:
    linked = set(db.scalars(select(m.MatterSource.matter_id).where(m.MatterSource.source_id == source.id)))
    return linked | ({source.matter_id} if source.matter_id else set())


KINDS = {"recording": ["audio"], "transcript": ["transcript"], "email": ["email", "attachment"], "document": ["document", "note", "bundle"]}


def preview(db: Session) -> dict[str, Any]:
    """List what enabled rules would delete. Held records, open matters and evidence in use are kept, with the reason."""
    rules = db.scalars(select(m.RetentionRule).where(m.RetentionRule.enabled, m.RetentionRule.archived_at.is_(None))).all()
    clients, matters = held(db)
    remove: list[dict[str, Any]] = []
    keep: list[dict[str, Any]] = []
    own = {(r.category, r.client_id): r for r in rules}
    seen: set[uuid.UUID] = set()
    for rule in rules:
        cutoff = m.now() - timedelta(days=rule.days)
        if rule.category == "temp_export":
            for e in db.scalars(select(m.DocumentExport).where(m.DocumentExport.created_at < cutoff, m.DocumentExport.watermark)):
                if (rule.client_id is None and ("temp_export", e.client_id) in own) or (rule.client_id and rule.client_id != e.client_id):
                    continue
                (keep if e.client_id in clients else remove).append({"kind": "export", "id": str(e.id), "title": f"Draft export ({e.format})", "rule": rule.category, "client_id": str(e.client_id), "reason": "Legal hold" if e.client_id in clients else None})
            continue
        stmt = select(m.Source).where(m.Source.state != "purged")
        if rule.category == "closed_matter":
            closed = select(m.Matter.id).where(m.Matter.status == "closed", m.Matter.closed_at < cutoff)
            stmt = stmt.where(or_(m.Source.matter_id.in_(closed), m.Source.id.in_(select(m.MatterSource.source_id).where(m.MatterSource.matter_id.in_(closed)))))
        else:
            stmt = stmt.where(m.Source.kind.in_(KINDS[rule.category]), m.Source.created_at < cutoff)
        if rule.client_id:
            stmt = stmt.where(m.Source.client_id == rule.client_id)
        for s in db.scalars(stmt):
            if s.id in seen or (rule.client_id is None and (rule.category, s.client_id) in own):
                continue
            seen.add(s.id)
            linked = _matters_of(db, s)
            reason = None
            if s.client_id in clients or linked & matters:
                reason = "Legal hold"
            elif linked and db.scalar(select(m.Matter.id).where(m.Matter.id.in_(linked), m.Matter.status != "closed").limit(1)):
                reason = "Used in an open matter"
            elif rule.category == "closed_matter" and db.scalar(select(m.Matter.id).where(m.Matter.id.in_(linked), m.Matter.closed_at >= cutoff).limit(1)):
                reason = "Used in a matter that is not due yet"
            elif db.scalar(select(m.ClientPolicyVersion.id).join(m.SourceVersion, m.SourceVersion.id == m.ClientPolicyVersion.source_version_id).where(m.SourceVersion.source_id == s.id).limit(1)):
                reason = "A client policy"
            elif rule.category != "closed_matter" and db.scalar(select(m.EvidenceLink.id).join(m.SourceVersion, m.SourceVersion.id == m.EvidenceLink.source_version_id).where(m.SourceVersion.source_id == s.id).limit(1)):
                reason = "Cited as evidence"
            item = {"kind": "source", "id": str(s.id), "title": s.title, "rule": rule.category, "client_id": str(s.client_id) if s.client_id else None, "reason": reason}
            (keep if reason else remove).append(item)
        if rule.category == "closed_matter":
            for x in db.scalars(select(m.Matter).where(m.Matter.status == "closed", m.Matter.closed_at < cutoff, m.Matter.client_id == rule.client_id if rule.client_id else true())):
                if rule.client_id is None and ("closed_matter", x.client_id) in own:
                    continue
                p = erase.plan(db, "matters", x)
                why = erase.blocked(db, p)
                if why and (x.client_id in clients or x.id in matters):
                    why = "Legal hold"
                (keep if why else remove).append({"kind": "matter", "id": str(x.id), "title": f"{x.reference} {x.title}: the case record and everything typed in it", "rule": rule.category,
                                                  "client_id": str(x.client_id), "reason": why, "digest": p.digest()})  # fmt: skip
    return {"remove": sorted(remove, key=lambda x: (x["kind"], x["id"])), "keep": keep, "backup_note": "Backups made before the purge keep these files until they expire under the backup schedule."}


def purge_payload(plan: dict[str, Any]) -> dict[str, Any]:
    return {"remove": [[x["kind"], x["id"], *([x["digest"]] if "digest" in x else [])] for x in plan["remove"]]}


def request_purge(ctx: Ctx) -> tuple[m.Approval, dict[str, Any]]:
    plan = preview(ctx.db)
    if not plan["remove"]:
        raise conflict("nothing_to_purge", "No records are due for deletion")
    row = approvals.request(ctx, "retention.purge", "all", purge_payload(plan), {"count": len(plan["remove"]), "remove": [{k: v for k, v in x.items() if k != "digest"} for x in plan["remove"][:500]]}, None)
    return row, plan


def purge(ctx: Ctx, approval_id: uuid.UUID) -> m.PurgeRun:
    """Delete exactly the approved list. The plan is worked out again first, so a new hold stops it."""
    ctx.require_owner()
    db = ctx.db
    plan = preview(db)
    used = approvals.consume(db, approval_id, "retention.purge", "all", purge_payload(plan))
    used.summary = {"count": len(plan["remove"])}  # The names go with the records.
    set_purge_mode(db)
    pointers: list[str] = []
    for x in plan["remove"]:
        if x["kind"] == "export":
            e = db.get(m.DocumentExport, uuid.UUID(x["id"]))
            if e:
                pointers.append(e.pointer)
                db.delete(e)
            continue
        if x["kind"] == "matter":
            continue
        s = db.get(m.Source, uuid.UUID(x["id"]))
        if s:
            pointers += purge_source(db, s)
    db.flush()
    for x in plan["remove"]:  # After the files, which may be shared between two matters that are both due.
        if x["kind"] == "matter" and (matter := db.get(m.Matter, uuid.UUID(x["id"]))):
            pointers += erase.apply(db, erase.plan(db, "matters", matter))
    run = m.PurgeRun(approval_id=approval_id, manifest={"removed": [{k: x[k] for k in ("kind", "id", "rule", "client_id")} for x in plan["remove"]]}, status="completed", completed_at=m.now())
    db.add(run)
    db.flush()
    ctx.audit("retention.purged", run, details={"count": len(plan["remove"])})
    db.commit()
    for p in pointers:
        storage.delete(p)
    return run


def _purge_references(db: Session, ids: list[uuid.UUID]) -> None:
    """What the hearing scripts quoted from a removed file, and what was read out of it."""
    C, P, S = m.Citation, m.ChangeProposal, m.ScriptVersion
    gone = {str(x) for x in db.scalars(select(C.id).where(C.source_version_id.in_(ids)))}
    if gone:
        db.execute(delete(m.CaseSuggestion).where(m.CaseSuggestion.citation_id.in_([uuid.UUID(x) for x in gone])))
        matters = select(C.matter_id).where(C.source_version_id.in_(ids))
        for row in db.scalars(select(S).where(S.matter_id.in_(matters))).all():
            sections = [{**s, "blocks": [{**b, "text": "[Removed with the document that this quoted]", "citations": []} if gone & set(b.get("citations", [])) else b for b in s["blocks"]]} for s in row.content["sections"]]
            if sections != row.content["sections"]:
                db.execute(update(S).where(S.id == row.id).values(content={**row.content, "sections": sections}))
        for p in db.scalars(select(P).where(P.matter_id.in_(matters), P.target == "script")).all():
            if any(x in f"{p.before}{p.after}" for x in gone):
                db.delete(p)
        db.flush()
        db.execute(delete(C).where(C.source_version_id.in_(ids)))
    transcripts = list(db.scalars(select(m.TranscriptVersion).where(m.TranscriptVersion.source_version_id.in_(ids))))
    for meeting_id in {t.meeting_id for t in transcripts}:
        db.execute(delete(P).where(P.meeting_id == meeting_id, P.target == "record"))
        for review in db.scalars(select(m.ChairReview).where(m.ChairReview.meeting_id == meeting_id)).all():
            review.items = [x for x in review.items if x["yours"] or not x["refs"]]
    db.execute(delete(m.DocumentAnalysis).where(m.DocumentAnalysis.source_version_id.in_(ids)))
    db.execute(delete(m.SourceLayout).where(m.SourceLayout.source_version_id.in_(ids)))
    db.execute(update(m.TranscriptIntake).where(m.TranscriptIntake.source_version_id.in_(ids)).values(source_version_id=None, candidates=[]))
    db.execute(update(m.FolderItem).where(m.FolderItem.version_id.in_(ids)).values(version_id=None))
    db.execute(update(m.CaseDocument).where(m.CaseDocument.reviewed_version_id.in_(ids)).values(reviewed_version_id=None))


def purge_source(db: Session, s: m.Source, label: str = "[Removed under the retention schedule]") -> list[str]:
    """Remove content and every index of it. A tombstone row stays, so the deletion itself can be shown."""
    V = m.SourceVersion
    versions = list(db.scalars(select(V).where(V.source_id == s.id)))
    ids = [v.id for v in versions]
    pointers = [v.pointer for v in versions]
    if ids:
        links = select(m.EvidenceLink.id).where(m.EvidenceLink.source_version_id.in_(ids))
        db.execute(delete(m.FindingEvidence).where(m.FindingEvidence.evidence_link_id.in_(links)))
        db.execute(delete(m.EvidenceLink).where(m.EvidenceLink.source_version_id.in_(ids)))
        db.execute(delete(m.AiContextItem).where(m.AiContextItem.source_version_id.in_(ids)))
        db.execute(delete(m.SourceChunk).where(m.SourceChunk.source_version_id.in_(ids)))
        _purge_references(db, ids)
        db.execute(update(m.ChronologyEvent).where(m.ChronologyEvent.source_version_id.in_(ids)).values(source_version_id=None))
        for model, column in ((m.EmailMessage, "source_version_id"), (m.Attachment, "source_version_id"), (m.Bundle, "output_version_id"), (m.Capture, "audio_version_id"),
                              (m.Recording, "source_version_id"), (m.Recording, "normalised_version_id"), (m.Document, "imported_version_id"), (m.SourceVersion, "derived_from_id")):  # fmt: skip
            values: dict[str, Any] = {column: None}
            if model is m.EmailMessage:
                values.update(body_text="[Removed under the retention schedule]")
            db.execute(update(model).where(getattr(model, column).in_(ids)).values(**values))
        transcripts = select(m.TranscriptVersion.id).where(m.TranscriptVersion.source_version_id.in_(ids))
        found = list(db.scalars(transcripts))
        if s.kind == "transcript" and s.external_id and s.external_id.startswith("transcript:"):
            found += list(db.scalars(select(m.TranscriptVersion.id).where(m.TranscriptVersion.meeting_id == uuid.UUID(s.external_id.split(":")[1]))))
        if s.kind == "transcript":
            db.execute(delete(m.TranscriptSegment).where(m.TranscriptSegment.transcript_id.in_(found)))
        db.execute(update(m.TranscriptVersion).where(m.TranscriptVersion.source_version_id.in_(ids)).values(source_version_id=None))
        keep = set(db.scalars(select(m.ClientPolicyVersion.source_version_id).where(m.ClientPolicyVersion.source_version_id.in_(ids)))) | set(db.scalars(select(m.TemplateVersion.docx_version_id).where(m.TemplateVersion.docx_version_id.in_(ids))))
        if keep:
            raise conflict("policy_in_use", f"“{s.title}” is a client policy or template. Archive that record before purging")
        db.execute(delete(V).where(V.id.in_(ids)))
    db.execute(delete(m.PrepPack).where(m.PrepPack.client_id == s.client_id, cast(m.PrepPack.content, String).contains(str(s.id))))  # They name the file, and can be prepared again.
    s.state, s.title, s.path = "purged", label, None
    return pointers


# --- Backup and restore -----------------------------------------------------------------------------------------
def _pg_env() -> tuple[list[str], dict[str, str], str]:
    url = make_url(get_settings().sqlalchemy_url)
    args = ["-h", url.host or "localhost", "-p", str(url.port or 5432), "-U", url.username or "stratum"]
    return args, {"PATH": os.environ.get("PATH", ""), "PGPASSWORD": str(url.password or "")}, url.database or "stratum"


def _run(command: list[str], env: dict[str, str]) -> None:
    outside()
    done = subprocess.run(command, env=env, capture_output=True, check=False, timeout=6 * 3600)  # noqa: S603
    if done.returncode:
        # The first error line names a database object, never a row, a password or a file's contents.
        reason = next((line for line in done.stderr.decode(errors="replace").splitlines() if "error:" in line), "no reason given")
        raise Permanent(f"{Path(command[0]).name} failed: {reason[:300]}")


KEEP_SCHEDULED, KEEP_FOR_COMPUTER = 14, 3


def create_backup(db: Session, progress: Any = None, for_computer: bool = False) -> dict[str, Any]:
    """One archive: the encrypted database dump, the encrypted manifest, and evidence blobs, which are already encrypted.

    Backups made for a computer to download have their own name and limit, so they never push out the scheduled ones."""
    s = get_settings()
    s.backup_dir.mkdir(parents=True, exist_ok=True)
    rows: list[Any] = list(db.execute(select(m.SourceVersion.pointer, m.SourceVersion.size, m.SourceVersion.sha256)))
    rows += db.execute(select(m.DocumentExport.pointer, m.DocumentExport.size, m.DocumentExport.sha256)).all()
    need = sum(r.size for r in rows)
    if shutil.disk_usage(s.backup_dir).free < need * 1.05 + s.min_free_disk_bytes:
        raise Permanent("There is not enough space for a backup")
    db.commit()
    name = f"stratum-{m.now().strftime('%Y%m%dT%H%M%SZ')}{'-computer' if for_computer else ''}.tar"
    args, env, database = _pg_env()
    with tempfile.TemporaryDirectory(dir=storage.temp_dir()) as tmp:
        work = Path(tmp)
        _run(["pg_dump", *args, "-Fc", "-f", str(work / "db.dump"), database], env)
        manifest = {"created_at": m.now().isoformat(), "blobs": [{"pointer": r.pointer, "size": r.size, "sha256": r.sha256} for r in rows]}
        (work / "manifest.json").write_text(json.dumps(manifest))
        target = s.backup_dir / (name + ".partial")
        with tarfile.open(target, "w") as tar:
            for file in ("manifest.json", "db.dump"):
                with (work / file).open("rb") as src, (work / f"{file}.enc").open("wb") as dst:
                    crypto.encrypt_stream(src, dst)
                info = tar.gettarinfo(str(work / f"{file}.enc"), f"{file}.enc")
                info.pax_headers = {"stratum.size": str((work / file).stat().st_size)}
                with (work / f"{file}.enc").open("rb") as src:
                    tar.addfile(info, src)
            for n, r in enumerate(rows):
                path = storage.blob_path(r.pointer)
                if path.exists():
                    tar.add(path, f"blobs/{r.pointer}")
                if progress and n % 50 == 0:
                    progress()
    final = s.backup_dir / name
    target.rename(final)
    digest = _sha(final)
    offhost = False
    if s.offhost_backup_dir:
        s.offhost_backup_dir.mkdir(parents=True, exist_ok=True)
        copy = s.offhost_backup_dir / name
        shutil.copyfile(final, copy)
        offhost = _sha(copy) == digest
    pattern, keep = ("stratum-*Z-computer.tar", KEEP_FOR_COMPUTER) if for_computer else ("stratum-*Z.tar", KEEP_SCHEDULED)
    for path in sorted(s.backup_dir.glob(pattern))[:-keep]:
        path.unlink()
    return {"filename": name, "sha256": digest, "size": final.stat().st_size, "offhost": offhost, "blobs": len(rows)}


def _sha(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def _open_part(tar: tarfile.TarFile, name: str, target: Path) -> None:
    info = tar.getmember(name)
    src = tar.extractfile(info)
    assert src is not None
    with target.open("wb") as out:
        for piece in crypto.decrypt_stream(src, int(info.pax_headers["stratum.size"])):  # type: ignore[arg-type]
            out.write(piece)


def stop_calendar_writing(url: str) -> None:
    """After a restore. What Stratum remembers of its copies is as old as the backup, so nothing may be written until the owner says so."""
    engine = create_engine(url)
    try:
        with engine.begin() as c:
            c.execute(text("DELETE FROM settings WHERE key = 'calendar_writing'"))
            if c.scalar(text("SELECT to_regclass('calendar_syncs')")):
                reason = "Stratum was restored from a backup. Do a trial run, and approve the rules again"
                c.execute(text("UPDATE calendar_syncs SET state = 'held', held_reason = :r, locked_until = NULL WHERE state = 'active'"), {"r": reason})
                c.execute(text("UPDATE calendars SET reading_until = NULL, full_read_at = NULL"))
    finally:
        engine.dispose()


def verify_backup(path: Path, database: str, blob_target: Path | None = None) -> dict[str, Any]:
    """Restore into an empty database and check every blob against its recorded hash. Never touches the live database."""
    args, env, live = _pg_env()
    if database == live and blob_target is None:
        raise Permanent("A drill cannot run on the live database")
    checked = bad = 0
    with tempfile.TemporaryDirectory(dir=storage.temp_dir()) as tmp, tarfile.open(path) as tar:
        work = Path(tmp)
        _open_part(tar, "manifest.json.enc", work / "manifest.json")
        _open_part(tar, "db.dump.enc", work / "db.dump")
        manifest = json.loads((work / "manifest.json").read_text())
        _run(["pg_restore", *args, "--no-owner", "--no-comments", "--exit-on-error", "-d", database, str(work / "db.dump")], env)
        for b in manifest["blobs"]:
            if not storage.POINTER.match(b["pointer"]):
                raise Permanent("The backup manifest is not valid")
            checked += 1
            try:
                src = tar.extractfile(f"blobs/{b['pointer']}")
                assert src is not None
                h = hashlib.sha256()
                for piece in crypto.decrypt_stream(src, b["size"]):  # type: ignore[arg-type]
                    h.update(piece)
                good = h.hexdigest() == b["sha256"]
            except (KeyError, crypto.CryptoError, AssertionError):
                good = False
            bad += not good
            if good and blob_target is not None:
                out = blob_target / b["pointer"]
                out.parent.mkdir(parents=True, exist_ok=True)
                again = tar.extractfile(f"blobs/{b['pointer']}")
                assert again is not None
                with out.open("wb") as fh:
                    shutil.copyfileobj(again, fh)
    url = make_url(get_settings().sqlalchemy_url).set(database=database)
    engine = create_engine(url)
    try:
        with Session(engine) as restored:
            chain = audit.verify_chain(restored)
            counts = {t.__tablename__: restored.scalar(select(func.count()).select_from(t)) for t in (m.Client, m.Matter, m.SourceVersion, m.AuditEvent)}
            revision = restored.scalar(text("SELECT version_num FROM alembic_version"))
    finally:
        engine.dispose()
    return {"blobs_checked": checked, "blobs_bad": bad, "audit_chain": chain, "counts": counts, "schema": revision, "backup_created_at": manifest["created_at"], "passed": bad == 0 and chain["valid"]}


def request_backup(db: Session, for_computer: bool = False) -> tuple[m.Job, bool]:
    """Start a backup, or join the one that is already waiting or running, so two never run for the same purpose."""
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('stratum.request_backup'))"))
    active = db.scalar(select(m.Job).where(m.Job.kind == "ops.backup", m.Job.status.in_(("queued", "running"))).order_by(m.Job.created_at.desc()).limit(1))
    if active:
        return active, True
    return enqueue(db, "ops.backup", {"for_computer": True} if for_computer else None, priority="interactive", max_attempts=1), False


@job("ops.backup", "maintenance")
def backup_job(db: Session, row: m.Job) -> dict[str, Any]:
    run = m.BackupRun(kind="backup")
    db.add(run)
    db.commit()
    run_id = run.id
    try:
        done = create_backup(db, lambda: heartbeat(db, row), for_computer=bool(row.payload.get("for_computer")))
    except Exception as exc:
        db.rollback()
        run = db.get(m.BackupRun, run_id)  # type: ignore[assignment]
        run.status, run.error, run.finished_at = "failed", str(exc)[:500] if isinstance(exc, Permanent) else type(exc).__name__, m.now()
        audit.record(db, "backup.failed", target=run, details={"error": run.error})
        db.commit()
        raise
    run.status, run.finished_at, run.verification = "succeeded", m.now(), {"blobs": done["blobs"]}
    run.filename, run.sha256, run.size, run.offhost = done["filename"], done["sha256"], done["size"], done["offhost"]
    audit.record(db, "backup.created", target=run, details={"sha256": done["sha256"], "offhost": done["offhost"]})
    return {k: done[k] for k in ("filename", "blobs", "offhost")}


@job("ops.restore_drill", "maintenance")
def drill_job(db: Session, row: m.Job) -> dict[str, Any]:
    s = get_settings()
    last = db.scalar(select(m.BackupRun).where(m.BackupRun.kind == "backup", m.BackupRun.status == "succeeded").order_by(m.BackupRun.finished_at.desc()).limit(1))
    if last is None or not last.filename or not (s.backup_dir / last.filename).is_file():
        raise Permanent("Make a backup first")
    path = s.backup_dir / last.filename
    run = m.BackupRun(kind="restore_drill", filename=last.filename)
    db.add(run)
    db.commit()
    run_id, name = run.id, f"stratum_drill_{uuid.uuid4().hex[:12]}"
    args, env, _ = _pg_env()
    started = m.now()
    try:
        if _sha(path) != last.sha256:
            raise Permanent("The backup file does not match its recorded hash")
        _run(["createdb", *args, name], env)
        try:
            result = verify_backup(path, name)
        finally:
            _run(["dropdb", *args, "--if-exists", name], env)
    except Exception as exc:
        db.rollback()
        run = db.get(m.BackupRun, run_id)  # type: ignore[assignment]
        run.status, run.error, run.finished_at = "failed", str(exc)[:500] if isinstance(exc, Permanent) else type(exc).__name__, m.now()
        db.commit()
        raise Permanent(run.error) from exc
    result["seconds"] = round((m.now() - started).total_seconds(), 1)
    run.status, run.verification, run.finished_at, run.sha256 = "succeeded" if result["passed"] else "failed", result, m.now(), last.sha256
    audit.record(db, "backup.restore_drill", target=run, details={"passed": result["passed"]})
    return {"passed": result["passed"]}


@job("ops.maintenance", "maintenance")
def maintenance(db: Session, row: m.Job) -> dict[str, Any]:
    """Housekeeping that never touches evidence."""
    from ..ai import gpu

    at = m.now()
    gpu.clear_stale(db)
    db.execute(update(m.Approval).where(m.Approval.status.in_(("pending", "approved")), m.Approval.expires_at < at).values(status="expired", version=m.Approval.version + 1))
    db.execute(delete(m.LiveEvent).where(m.LiveEvent.at < at - timedelta(days=3)))
    db.execute(delete(m.IdempotencyKey).where(m.IdempotencyKey.created_at < at - timedelta(days=2)))
    db.execute(delete(m.OAuthState).where(m.OAuthState.expires_at < at - timedelta(days=1)))
    db.execute(delete(m.DeviceLogin).where(m.DeviceLogin.expires_at < at - timedelta(days=1)))
    db.execute(delete(m.Outbox).where(m.Outbox.topic == "job.wake", m.Outbox.state == "delivered", m.Outbox.created_at < at - timedelta(days=7)))
    # Calendar changes that nobody approved. Those that were attempted are kept.
    db.execute(delete(m.Outbox).where(m.Outbox.topic == "calendar.write", m.Outbox.state == "pending", m.Outbox.attempts == 0, m.Outbox.created_at < at - timedelta(days=2),
               ~select(m.Job.id).where(m.Job.kind == "calendar.write", m.Job.payload["outbox_id"].astext == cast(m.Outbox.id, String)).exists()))  # fmt: skip
    # Calendars are read every few minutes. What was done is in the copies, the runs with a result, and the audit log.
    db.execute(delete(m.Outbox).where(m.Outbox.topic == "calendar.write", m.Outbox.state.in_(("delivered", "failed")), m.Outbox.payload["link_id"].astext.is_not(None), m.Outbox.created_at < at - timedelta(days=7)))
    db.execute(delete(m.Job).where(m.Job.kind.in_(("calendar.sync", "calendar.write", "sync.calendar")), m.Job.status == "succeeded", m.Job.finished_at < at - timedelta(days=2)))
    db.execute(delete(m.Job).where(m.Job.status == "succeeded", m.Job.finished_at < at - timedelta(days=30)))
    stale = m.now().timestamp() - 24 * 3600
    for path in storage.temp_dir().iterdir():
        if path.is_file() and path.stat().st_mtime < stale:
            path.unlink(missing_ok=True)
    return {"done": True}
