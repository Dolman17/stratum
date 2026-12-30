"""Dropbox folders that a person linked to a case, or to a client as a library of policies or templates.

Read only. Nothing is ever written, renamed, moved or shared at Dropbox from here. What a folder may show is checked again on
the server for every listing, download and later use, and a change of scope stops work that began before it."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from .. import models as m
from ..context import Ctx
from ..errors import ApiError, conflict, invalid
from ..events import emit
from ..integrations import dropbox
from ..integrations.base import Api, AuthExpired, CursorExpired, Forbidden, NotFound, ProviderError, Temporary, require
from ..jobs import Permanent, Retry, enqueue, heartbeat, job, notify
from . import hearing_settings, ingestion

AT_ONCE, TRIES, HOLD = 200, 5, timedelta(minutes=15)
PREVIEW_PAGES = 4


class Stopped(Exception):
    """The folder was unlinked, paused or changed while this work was going on."""


def _api(db: Session, account: m.IntegrationAccount) -> Api:
    from ..integrations.sync import api_for

    return api_for(db, account)


def below(path: str, root: str) -> bool:
    return path.lower().startswith(root.lower().rstrip("/") + "/")


def overlaps(a: str, b: str) -> bool:
    return a.lower() == b.lower() or below(a, b) or below(b, a)


def account_for(db: Session, account_id: uuid.UUID) -> m.IntegrationAccount:
    account = db.get(m.IntegrationAccount, account_id)
    if account is None or account.provider != "dropbox" or account.archived_at is not None or account.status == "disconnected":
        raise invalid("Choose a connected Dropbox account", account_id="Not connected")
    return account


def _translate(exc: ProviderError) -> ApiError:
    code = {AuthExpired: "reconnect", Forbidden: "forbidden_by_provider", Temporary: "provider_busy"}.get(type(exc), "provider_error")
    return ApiError(409 if isinstance(exc, (AuthExpired, Forbidden)) else 503, code, str(exc))


# --- Choosing a folder --------------------------------------------------------------------------------------------
def problem(db: Session, client_id: uuid.UUID, matter_id: uuid.UUID | None, purpose: str, account_id: uuid.UUID, path: str, namespace: str | None, but: uuid.UUID | None = None) -> str | None:
    """Why this folder may not be linked, or None. A folder must never show one case or client the files of another."""
    parts = path.split("/")
    if not path.startswith("/") or len(path.strip("/")) == 0 or ".." in parts or "." in parts:
        return "Choose a folder below the top of the account"
    for link in db.scalars(select(m.FolderLink).where(m.FolderLink.state != "unlinked", m.FolderLink.id != (but or uuid.uuid4()))):
        if link.namespace == namespace and overlaps(path, link.path):
            if link.client_id != client_id:
                return "This folder overlaps a folder of another client"
            return "This folder overlaps one that is already linked to a case or library of this client. Choose a separate folder"
    if namespace is None:
        for root in db.scalars(select(m.ClientFolderRoot).where(m.ClientFolderRoot.archived_at.is_(None))):
            if not overlaps(path, root.path):
                continue
            if root.client_id != client_id:
                return "This folder overlaps another client's folder"
            if not below(path, root.path):
                return "This is the client's whole folder, or holds it. Choose the folder of this one case"
    return None


def shared_already(db: Session, client_id: uuid.UUID, path: str) -> int:
    """Files that the client's own folder link had already filed for the whole client."""
    S = m.Source
    rows = db.scalars(select(S.path).where(S.client_id == client_id, S.provider == "dropbox", S.external_id.like("dropbox:%"), S.state == "active", S.path.is_not(None)))
    return sum(below(p or "", path) for p in rows)


def browse(ctx: Ctx, account_id: uuid.UUID, client_id: uuid.UUID, path: str, cursor: str | None, limit: int = 100) -> dict[str, Any]:
    """Folders only, a page at a time. Folders that belong to other clients are shown as not available, without a way in."""
    ctx.require_owner()
    ctx.full_client(client_id)
    db, account = ctx.db, account_for(ctx.db, account_id)
    require(account, "files_read", "read files")
    path = path.rstrip("/")
    if path and (not path.startswith("/") or ".." in path.split("/")):
        raise invalid("Enter a folder that starts with /", path="Not a folder")
    try:
        api = _api(db, account)
        namespace = dropbox.team_space(api)
        if path and other_client(db, client_id, path, namespace):
            raise ApiError(403, "forbidden", "That folder belongs to another client")
        page = dropbox.page(api, path, namespace, cursor, False, limit)
    except (CursorExpired, dropbox.Conflict) as exc:
        raise ApiError(404, "not_found", "That folder does not exist, or the listing is out of date. Open it again") from exc
    except ProviderError as exc:
        raise _translate(exc) from exc
    folders = []
    for e in page["entries"]:
        if e[".tag"] == "folder":
            shut = other_client(db, client_id, e["path_display"], namespace)
            folders.append({"id": e["id"], "name": e["name"], "path": e["path_display"], "available": not shut, "reason": "Belongs to another client" if shut else None})
    folders.sort(key=lambda x: x["name"].lower())
    crumbs, at = [{"name": "Dropbox", "path": ""}], ""
    for part in path.strip("/").split("/") if path else []:
        at += "/" + part
        crumbs.append({"name": part, "path": at})
    files = sum(e[".tag"] == "file" for e in page["entries"])
    return {"path": path, "namespace": namespace, "breadcrumbs": crumbs, "folders": folders, "files": files, "next_cursor": page["cursor"] if page["has_more"] else None}


def other_client(db: Session, client_id: uuid.UUID, path: str, namespace: str | None) -> bool:
    """The folder lies in, or is, one that another client has. A folder above it may still be opened to look for the right one."""
    links = select(m.FolderLink.path).where(m.FolderLink.client_id != client_id, m.FolderLink.state != "unlinked", m.FolderLink.namespace.is_not_distinct_from(namespace))
    paths = list(db.scalars(links))
    if namespace is None:
        paths += db.scalars(select(m.ClientFolderRoot.path).where(m.ClientFolderRoot.client_id != client_id, m.ClientFolderRoot.archived_at.is_(None)))
    return any(path.lower() == p.lower() or below(path, p) for p in paths)


def look(ctx: Ctx, account_id: uuid.UUID, client_id: uuid.UUID, matter_id: uuid.UUID | None, purpose: str, path: str, recursive: bool, but: uuid.UUID | None = None) -> dict[str, Any]:
    """What a link would cover, before anything is read or stored."""
    ctx.require_owner()
    ctx.full_client(client_id)
    if matter_id and ctx.get(m.Matter, matter_id).client_id != client_id:
        raise invalid("The matter belongs to a different client", matter_id="Different client")
    db, account = ctx.db, account_for(ctx.db, account_id)
    require(account, "files_read", "read files")
    if not path.startswith("id:"):
        path = path.rstrip("/")
        if reason := problem(db, client_id, matter_id, purpose, account_id, path, None, but) if not path or not path.startswith("/") else None:
            raise invalid(reason, path=reason)
    try:
        api = _api(db, account)
        namespace = dropbox.team_space(api)
        found = dropbox.folder(api, path, namespace)
        if found is None:
            raise invalid("There is no such folder in this Dropbox account", path="Not found")
        reason = problem(db, client_id, matter_id, purpose, account_id, found["path_display"], namespace, but)
        files = folders = size = 0
        kinds: dict[str, int] = {}
        unread: list[str] = []
        more = False
        if reason is None:
            cursor = None
            for _ in range(PREVIEW_PAGES):
                page = dropbox.page(api, found["id"], namespace, cursor, recursive)
                for e in page["entries"]:
                    if e[".tag"] == "folder":
                        folders += e["id"] != found["id"]
                    elif e[".tag"] == "file":
                        files, size = files + 1, size + e["size"]
                        ext = PurePosixPath(e["name"]).suffix.lower() or "no extension"
                        kinds[ext] = kinds.get(ext, 0) + 1
                        if why := cannot_read(e["name"], e["size"], e.get("is_downloadable", True)):
                            unread.append(f"{e['name']}: {why}")
                cursor, more = page["cursor"], page["has_more"]
                if not more:
                    break
    except ProviderError as exc:
        raise _translate(exc) from exc
    return {"account_id": account_id, "account": account.external_account, "folder_id": found["id"], "name": found["name"], "path": found["path_display"], "namespace": namespace, "recursive": recursive, "problem": reason,
            "files": files, "folders": folders, "size": size, "kinds": kinds, "not_readable": unread[:20], "not_readable_count": len(unread), "more": more,
            "already_shared": shared_already(db, client_id, found["path_display"]) if namespace is None else 0}  # fmt: skip


def clean_exclusions(values: list[str]) -> list[str]:
    out = []
    for v in values:
        x = v.strip().lower().strip("/") + ("/" if v.strip().endswith("/") else "")
        if not x.strip("/"):
            continue
        if ".." in x.split("/") or len(x) > 900:
            raise invalid("An exclusion must be a file or folder below the linked folder", exclusions="Not valid")
        out.append(x)
    return sorted(set(out))


def link(ctx: Ctx, account_id: uuid.UUID, client_id: uuid.UUID, matter_id: uuid.UUID | None, purpose: str, folder_id: str, recursive: bool, exclusions: list[str], matters: list[uuid.UUID], interval: int | None) -> m.FolderLink:
    """Make the link that a person confirmed. The folder is looked up again by its ID, so that nothing sent by a browser is trusted."""
    if (purpose == "evidence") != (matter_id is not None):
        raise invalid("Choose a case for evidence. A library belongs to the client", matter_id="Does not fit the purpose")
    exclusions = clean_exclusions([*exclusions, *hearing_settings.load(ctx.db).folder_exclusions])
    seen = look(ctx, account_id, client_id, matter_id, purpose, folder_id, recursive)
    if seen["problem"]:
        raise ApiError(409, "folder_overlap", seen["problem"])
    db = ctx.db
    db.execute(select(func.pg_advisory_xact_lock(7208)))  # Two people cannot link overlapping folders at the same moment.
    if again := problem(db, client_id, matter_id, purpose, account_id, seen["path"], seen["namespace"]):
        raise ApiError(409, "folder_overlap", again)
    row = db.scalar(select(m.FolderLink).where(m.FolderLink.account_id == account_id, m.FolderLink.folder_id == seen["folder_id"], m.FolderLink.client_id == client_id,
                                               m.FolderLink.matter_id.is_not_distinct_from(matter_id), m.FolderLink.purpose == purpose).order_by(m.FolderLink.created_at.desc()).limit(1).with_for_update())  # fmt: skip
    if row is None:
        row = m.FolderLink(client_id=client_id, matter_id=matter_id, account_id=account_id, purpose=purpose, folder_id=seen["folder_id"], path=seen["path"], generation=0)
        db.add(row)
    row.path, row.namespace, row.recursive, row.exclusions, row.state, row.archived_at = seen["path"], seen["namespace"], recursive, exclusions, "active", None
    row.generation += 1
    row.cursor = row.listing = row.last_error = None
    row.has_more, row.failures, row.running_until, row.next_sync_at, row.confirmed_by = False, 0, None, m.now(), ctx.user.id
    row.interval_minutes = interval or hearing_settings.load(db).folder_interval_minutes
    db.flush()
    if purpose != "evidence":
        share(ctx, row, matters)
    ctx.audit("folder.linked", row, details={"purpose": purpose, "matter_id": str(matter_id) if matter_id else None, "recursive": recursive})
    start(db, row, "interactive")
    return row


def share(ctx: Ctx, row: m.FolderLink, matters: list[uuid.UUID]) -> None:
    """Say which cases of the same client may use a library. Taking a case out ends its use at once."""
    if row.purpose == "evidence":
        raise conflict("not_a_library", "The folder of a case cannot be shared with other cases")
    db, wanted = ctx.db, set(matters)
    for mid in wanted:
        if ctx.get(m.Matter, mid).client_id != row.client_id:
            raise invalid("A library can only be used by cases of the same client", matter_ids="Different client")
    have = {x.matter_id: x for x in db.scalars(select(m.LibraryCase).where(m.LibraryCase.link_id == row.id))}
    sources = tree(db, sources_of(db, row.id))
    for mid, old in have.items():
        if mid not in wanted:
            db.delete(old)
            _withdraw(db, mid, sources)
    for mid in wanted - set(have):
        db.add(m.LibraryCase(client_id=row.client_id, matter_id=mid, link_id=row.id))
        if row.purpose == "policy":
            matter = db.get(m.Matter, mid)
            for s in db.scalars(select(m.Source).where(m.Source.id.in_(sources))):
                ingestion.link_matter(db, s, matter)  # type: ignore[arg-type]
                for v in db.scalars(select(m.SourceVersion.id).where(m.SourceVersion.source_id == s.id)).all():
                    enqueue(db, "case.filed", {"version_id": str(v), "matter_id": str(mid)}, client_id=row.client_id, matter_id=mid)
    if have.keys() != wanted:
        row.updated_at = m.now()
        ctx.audit("folder.shared", row, details={"cases": len(wanted)})
    db.flush()


def _withdraw(db: Session, matter_id: uuid.UUID, sources: set[uuid.UUID]) -> None:
    for x in db.scalars(select(m.MatterSource).where(m.MatterSource.matter_id == matter_id, m.MatterSource.source_id.in_(sources))):
        db.delete(x)


def sources_of(db: Session, link_id: uuid.UUID, *where: Any) -> set[uuid.UUID]:
    return {x for x in db.scalars(select(m.FolderItem.source_id).where(m.FolderItem.link_id == link_id, m.FolderItem.source_id.is_not(None), *where)) if x}


def tree(db: Session, sources: set[uuid.UUID]) -> set[uuid.UUID]:
    """These sources and everything that was found inside them."""
    out, layer = set(sources), set(sources)
    while layer:
        found = set(db.scalars(select(m.Source.id).where(or_(*(m.Source.external_id.like(ingestion.inside_key(s) + "%") for s in layer)))))
        layer = found - out
        out |= found
    return out


def change(ctx: Ctx, row: m.FolderLink, *, recursive: bool | None = None, exclusions: list[str] | None = None, interval: int | None = None, paused: bool | None = None) -> None:
    ctx.require_owner()
    if row.state == "unlinked":
        raise conflict("unlinked", "This folder is no longer linked")
    if interval is not None:
        row.interval_minutes = interval
        row.next_sync_at = min(row.next_sync_at or m.now(), m.now() + timedelta(minutes=interval))
    if paused is not None and paused != (row.state == "paused"):
        row.state = "paused" if paused else "active"
        row.generation += 1
        if not paused:
            row.last_error, row.failures = None, 0
        ctx.audit("folder.paused" if paused else "folder.resumed", row)
    scope = False
    if recursive is not None and recursive != row.recursive:
        row.recursive, scope = recursive, True
    if exclusions is not None and (cleaned := clean_exclusions(exclusions)) != row.exclusions:
        row.exclusions, scope = cleaned, True
    if scope:
        row.generation += 1
        row.cursor = row.listing = None  # The next listing is complete, so that nothing that is allowed again is missed.
        apply_scope(ctx.db, row)
        ctx.audit("folder.scope_changed", row, details={"exclusions": len(row.exclusions), "recursive": row.recursive})
    if row.state == "active" and (scope or paused is False):
        start(ctx.db, row, "interactive")
    ctx.db.flush()


def excluded(row: m.FolderLink, path: str) -> bool:
    inner = path[len(row.path.rstrip("/")) + 1 :].lower()
    return any(inner.startswith(x) if x.endswith("/") else inner == x or inner.startswith(x + "/") for x in row.exclusions)


def in_scope(row: m.FolderLink, path: str) -> bool:
    if not below(path, row.path) or ".." in path.split("/"):
        return False
    return row.recursive or "/" not in path[len(row.path.rstrip("/")) + 1 :]


def apply_scope(db: Session, row: m.FolderLink) -> None:
    for item in db.scalars(select(m.FolderItem).where(m.FolderItem.link_id == row.id)):
        out = excluded(row, item.path) or not in_scope(row, item.path)
        if out and item.state != "excluded":
            _put_aside(db, item, "excluded", "Left out by the settings of this folder")
        elif not out and item.state == "excluded":
            _wait(item)


def _wait(item: m.FolderItem) -> None:
    item.state, item.reason, item.attempts, item.retry_at, item.stored_revision = "waiting", None, 0, None, None


def _put_aside(db: Session, item: m.FolderItem, state: str, reason: str) -> None:
    item.state, item.reason = state, reason
    if item.source_id:
        for s in db.scalars(select(m.Source).where(m.Source.id.in_(tree(db, {item.source_id})))):
            if s.state == "purged":
                continue
            if state == "removed":
                s.state = "deleted_at_origin"
            s.archived_at = s.archived_at or m.now()  # Leaves every search. Earlier references still open the kept copy.


def _bring_back(db: Session, item: m.FolderItem) -> None:
    if item.source_id:
        for s in db.scalars(select(m.Source).where(m.Source.id.in_(tree(db, {item.source_id})))):
            if s.state != "purged":
                s.state, s.archived_at = "active", None


def unlink(ctx: Ctx, row: m.FolderLink) -> None:
    """Stop at once: no more reading, and nothing from the folder in any search, preparation or answer. Files that were cited are kept."""
    ctx.require_owner()
    if row.state == "unlinked":
        return
    db = ctx.db
    row.state, row.cursor, row.listing, row.next_sync_at, row.running_until = "unlinked", None, None, None, None
    row.generation += 1
    sources = tree(db, sources_of(db, row.id))
    db.execute(update(m.Source).where(m.Source.id.in_(sources), m.Source.archived_at.is_(None)).values(archived_at=m.now(), version=m.Source.version + 1))
    for x in db.scalars(select(m.LibraryCase).where(m.LibraryCase.link_id == row.id)).all():
        _withdraw(db, x.matter_id, sources)
        db.delete(x)
    db.execute(update(m.Job).where(m.Job.kind == "folder.sync", m.Job.status == "queued", m.Job.payload["link_id"].astext == str(row.id)).values(status="cancelled", finished_at=m.now()).execution_options(synchronize_session=False))
    ctx.audit("folder.unlinked", row, details={"files": len(sources)})
    emit(db, "folder", {"id": str(row.id), "state": "unlinked"}, row.client_id, row.matter_id)
    db.flush()


def set_item(ctx: Ctx, item: m.FolderItem, action: str) -> None:
    row = ctx.db.get(m.FolderLink, item.link_id, with_for_update=True)
    if row is None or row.state == "unlinked":
        raise conflict("unlinked", "This folder is no longer linked")
    inner = item.path[len(row.path.rstrip("/")) + 1 :].lower()
    if action == "exclude":
        row.exclusions = sorted({*row.exclusions, inner})
        _put_aside(ctx.db, item, "excluded", "Left out by you")
    elif action == "include":
        if inner not in row.exclusions:
            raise conflict("folder_excluded", "The folder of this file is left out. Change the exclusions of the linked folder")
        row.exclusions = [x for x in row.exclusions if x != inner]
        _wait(item)
        start(ctx.db, row, "interactive")
    else:
        if item.state not in ("failed", "blocked"):
            raise conflict("nothing_to_retry", "This file does not need another try")
        _wait(item)
        start(ctx.db, row, "interactive")
    ctx.audit(f"folder.file_{action}", item)
    ctx.db.flush()


# --- Reading ------------------------------------------------------------------------------------------------------
def start(db: Session, row: m.FolderLink, priority: str = "routine") -> m.Job:
    J = m.Job
    waiting = db.scalar(select(J).where(J.kind == "folder.sync", J.status == "queued", J.payload["link_id"].astext == str(row.id), J.payload["generation"].astext == str(row.generation)).limit(1))
    if waiting:
        from ..jobs import PRIORITY

        waiting.priority, waiting.run_after = min(waiting.priority, PRIORITY[priority]), min(waiting.run_after, m.now())
        return waiting
    return enqueue(db, "folder.sync", {"link_id": str(row.id), "generation": row.generation}, priority=priority, client_id=row.client_id, matter_id=row.matter_id)


def start_due(db: Session, now: datetime) -> int:
    """Called by the scheduler, which has no way out to the internet. It only queues the work."""
    L = m.FolderLink
    due = db.scalars(select(L).join(m.IntegrationAccount, m.IntegrationAccount.id == L.account_id).outerjoin(m.Matter, m.Matter.id == L.matter_id)
                     .where(L.state == "active", L.next_sync_at <= now, m.IntegrationAccount.status.in_(("connected", "error")), or_(L.matter_id.is_(None), m.Matter.status != "closed"))
                     .with_for_update(skip_locked=True, of=L)).all()  # fmt: skip
    for row in due:
        row.next_sync_at = now + timedelta(minutes=row.interval_minutes)
        start(db, row)
    return len(due)


def current(db: Session, link_id: uuid.UUID, generation: int) -> m.FolderLink:
    """The link, locked, if it is still the one that this work began with. Everything that is stored passes through here."""
    row = db.scalar(select(m.FolderLink).where(m.FolderLink.id == link_id).with_for_update().execution_options(populate_existing=True))
    if row is None or row.generation != generation or row.state != "active":
        db.rollback()
        raise Stopped
    return row


@job("folder.sync", "ingestion")
def sync(db: Session, job_row: m.Job) -> dict[str, Any]:
    L, now = m.FolderLink, m.now()
    link_id, generation = uuid.UUID(job_row.payload["link_id"]), int(job_row.payload["generation"])
    mine = db.execute(update(L).where(L.id == link_id, L.generation == generation, L.state == "active", or_(L.running_until.is_(None), L.running_until < now))
                      .values(running_until=now + HOLD, last_attempt_at=now).returning(L.id).execution_options(synchronize_session=False)).first()  # fmt: skip
    db.commit()
    if not mine:
        return {"skipped": "not active, changed, or already being read"}
    row = db.get(L, link_id, populate_existing=True)
    assert row is not None
    account = db.get(m.IntegrationAccount, row.account_id)
    run = m.SyncRun(account_id=row.account_id, stream=f"folder:{link_id}")
    db.add(run)
    db.commit()
    run_id, stats = run.id, {"seen": 0, "added": 0, "updated": 0, "removed": 0, "blocked": 0}
    error: Exception | None = None
    more = False
    try:
        if account is None or account.archived_at is not None or account.status not in ("connected", "error"):
            raise AuthExpired("Dropbox needs to be connected again")
        require(account, "files_read", "read files")
        api = _api(db, account)
        _list(db, job_row, api, row, generation, stats)
        more = _store(db, job_row, api, row, generation, stats)
    except Stopped:
        stats["stopped"] = 1
    except (ProviderError, ApiError) as exc:
        db.rollback()
        error = exc
    except BaseException:
        db.rollback()
        db.execute(update(L).where(L.id == link_id).values(running_until=None).execution_options(synchronize_session=False))
        db.commit()
        raise
    db.rollback()
    fresh, done = db.get(L, link_id, populate_existing=True, with_for_update=True), db.get(m.SyncRun, run_id, populate_existing=True)
    assert fresh is not None and done is not None
    done.finished_at, done.stats = m.now(), stats
    fresh.running_until = None
    if error is None:
        done.status = "succeeded"
        if not stats.get("stopped"):
            fresh.last_error, fresh.failures = None, 0
            if not more:
                fresh.last_success_at = m.now()
                fresh.next_sync_at = m.now() + timedelta(minutes=fresh.interval_minutes)
            else:
                start(db, fresh, _priority(job_row))
    else:
        done.status, done.error = "failed", str(error)[:500]
        fresh.last_error, fresh.failures = str(error)[:500], fresh.failures + 1
        fresh.next_sync_at = m.now() + timedelta(minutes=min(360, fresh.interval_minutes * 2 ** min(fresh.failures, 6)))
        if isinstance(error, AuthExpired):
            keeper = db.get(m.IntegrationAccount, fresh.account_id)
            if keeper is not None:
                keeper.status, keeper.last_error = "expired", str(error)[:500]
            for user_id in db.scalars(select(m.User.id).where(m.User.role == "owner", m.User.is_active)):
                notify(db, user_id, "folder_attention", "Dropbox needs to be connected again. Linked folders are not being read", "/settings/integrations", f"folder-auth:{fresh.account_id}:{m.now():%Y-%m-%d}")
    emit(db, "folder", {"id": str(link_id), "state": done.status}, fresh.client_id, fresh.matter_id)
    db.commit()
    if isinstance(error, Temporary):
        raise Retry(str(error), error.after) from error
    if error is not None:
        raise Permanent(str(error)) from error
    return {**stats, "more": more}


def _priority(job_row: m.Job) -> str:
    return "interactive" if job_row.priority <= 10 else "routine"


def _list(db: Session, job_row: m.Job, api: Api, row: m.FolderLink, generation: int, stats: dict[str, int]) -> None:
    """Take in every page of changes. The place in the list is saved together with what the page said, so nothing is lost or done twice."""
    link_id, namespace, folder_id = row.id, row.namespace, row.folder_id
    found = dropbox.folder(api, folder_id, namespace)
    if found is None:
        raise NotFound("The linked folder is no longer in Dropbox, or this account may no longer see it. Nothing was removed here")
    row = current(db, link_id, generation)
    if found["path_display"] != row.path:
        reason = problem(db, row.client_id, row.matter_id, row.purpose, row.account_id, found["path_display"], namespace, row.id)
        if reason:
            row.state, row.last_error = "paused", f"The folder was moved at Dropbox. {reason}"[:500]
            row.generation += 1
            db.commit()
            raise Stopped
        row.path, row.cursor, row.listing = found["path_display"], None, None
    db.commit()
    while True:
        cursor, recursive = row.cursor, row.recursive
        if cursor is None and row.listing is None:
            row = current(db, link_id, generation)
            row.listing = uuid.uuid4().hex
            db.commit()
        try:
            page = dropbox.page(api, folder_id, namespace, cursor, recursive)
        except CursorExpired:
            row = current(db, link_id, generation)
            row.cursor, row.listing = None, None
            db.commit()
            continue
        row = current(db, link_id, generation)
        for e in page["entries"]:
            _take(db, row, e, stats)
        row.cursor, row.has_more = page["cursor"], page["has_more"]
        if not page["has_more"] and row.listing:  # A full listing also shows what is gone.
            db.flush()
            gone = select(m.FolderItem).where(m.FolderItem.link_id == link_id, m.FolderItem.listing.is_distinct_from(row.listing), m.FolderItem.state != "removed")
            for item in db.scalars(gone):
                _put_aside(db, item, "removed", "No longer in the Dropbox folder")
                stats["removed"] += 1
            row.listing = None
        db.commit()
        _still_running(db, job_row, link_id)
        if not page["has_more"]:
            return


def _still_running(db: Session, job_row: m.Job, link_id: uuid.UUID) -> None:
    db.execute(update(m.FolderLink).where(m.FolderLink.id == link_id).values(running_until=m.now() + HOLD).execution_options(synchronize_session=False))
    heartbeat(db, job_row)


def _take(db: Session, row: m.FolderLink, e: dict[str, Any], stats: dict[str, int]) -> None:
    I = m.FolderItem  # noqa: E741
    path = e.get("path_display") or ""
    if e[".tag"] == "deleted":
        lower = path.lower()
        for gone in db.scalars(select(I).where(I.link_id == row.id, I.state != "removed", or_(func.lower(I.path) == lower, func.left(func.lower(I.path), len(lower) + 1) == lower + "/"))):
            _put_aside(db, gone, "removed", "Deleted or moved out of the folder at Dropbox")
            stats["removed"] += 1
        return
    if e[".tag"] != "file" or not in_scope(row, path):
        return
    stats["seen"] += 1
    found = db.scalar(select(I).where(I.link_id == row.id, I.external_id == e["id"]))
    item = found or I(client_id=row.client_id, matter_id=row.matter_id, link_id=row.id, external_id=e["id"], path=path, name=e["name"][:300])
    if found is None:
        db.add(item)
    moved = item.path != path
    item.path, item.name, item.size, item.revision, item.content_hash, item.listing = path, e["name"][:300], e["size"], e["rev"], e.get("content_hash"), row.listing or item.listing
    item.modified_at = datetime.fromisoformat(e["server_modified"]) if e.get("server_modified") else None
    if moved and item.source_id and (source := db.get(m.Source, item.source_id)) and source.state != "purged":
        source.path, source.title = path, item.name
    if excluded(row, path):
        if item.state != "excluded":
            _put_aside(db, item, "excluded", "Left out by the settings of this folder")
    elif item.stored_revision == item.revision:
        kept = db.get(m.Source, item.source_id) if item.source_id else None
        if item.state != "stored" or (kept is not None and kept.archived_at is not None):  # Also when the folder is linked again.
            _bring_back(db, item)
            item.state, item.reason = "stored", None
    elif why := cannot_read(item.name, item.size, e.get("is_downloadable", True)):
        item.state, item.reason = "blocked", why
        stats["blocked"] += 1
    else:
        _wait(item)
    db.flush()


def cannot_read(name: str, size: int, downloadable: bool) -> str | None:
    limit = ingestion.get_settings().max_upload_bytes
    ext = PurePosixPath(name).suffix.lower()
    if not downloadable:
        return "Dropbox does not allow this kind of file to be downloaded. Save a copy as PDF or Word"
    if ext in (".doc", ".xls", ".ppt"):
        return "This older Office format cannot be read safely. Save it as .docx or .xlsx"
    if ext not in ingestion.EXTENSIONS:
        return f"Files of this type ({ext or 'no extension'}) are not supported"
    if size == 0:
        return "The file is empty"
    if size > limit:
        return f"The file is larger than {limit // 1024 // 1024} MB"
    return None


def kind_for(purpose: str, name: str) -> str:
    if purpose != "evidence":
        return purpose
    mime = ingestion.EXTENSIONS.get(PurePosixPath(name).suffix.lower(), "")
    return "audio" if mime.startswith(ingestion.AUDIO) else "email" if mime in ingestion.HOLDERS[:2] else "document"


def _store(db: Session, job_row: m.Job, api: Api, row: m.FolderLink, generation: int, stats: dict[str, int]) -> bool:
    """Fetch the files that wait. Returns True when some are left for the next run, so that one folder never keeps the queue."""
    I, link_id = m.FolderItem, row.id  # noqa: E741
    ready = lambda: (I.link_id == link_id, or_(I.state == "waiting", (I.state == "failed") & (I.attempts < TRIES) & (I.retry_at <= m.now())))  # noqa: E731
    for _ in range(AT_ONCE):
        item = db.scalar(select(I).where(*ready()).order_by(I.path).limit(1))
        if item is None:
            return False
        item_id, revision = item.id, item.revision
        db.commit()
        problem_text = None
        data = b""
        try:
            data = dropbox.download(api, revision)
        except (NotFound, dropbox.Conflict):
            problem_text = "This version is no longer at Dropbox. The next check looks for a newer one"
        row = current(db, link_id, generation)
        item = db.get(I, item_id, populate_existing=True, with_for_update=True)
        if item is None or item.revision != revision or item.state not in ("waiting", "failed"):
            db.commit()
            continue
        if problem_text is None:
            try:
                with db.begin_nested():
                    created = _keep(db, row, item, data)
                stats["updated" if created == "updated" else "added"] += created is not None
                item.state, item.reason, item.stored_revision, item.retry_at = "stored", None, revision, None
            except ApiError as exc:
                if exc.status != 422:
                    raise
                item.state, item.reason = "blocked", exc.message[:300]
                stats["blocked"] += 1
        else:
            item.attempts += 1
            item.state, item.reason, item.retry_at = "failed", problem_text, m.now() + timedelta(minutes=5 * 2**item.attempts)
        db.commit()
        _still_running(db, job_row, link_id)
    return db.scalar(select(I.id).where(*ready()).limit(1)) is not None


def _keep(db: Session, row: m.FolderLink, item: m.FolderItem, data: bytes) -> str | None:
    out: str | None
    source = db.get(m.Source, item.source_id) if item.source_id else None
    if source is not None and source.state == "purged":
        raise invalid("This file was permanently removed from Stratum, so it is not stored again")
    if source is None:
        source, version = ingestion.add_source(
            db, ingestion.bytes_io(data), item.name, title=item.name, provider="dropbox", external_id=f"folder:{row.id}:{item.external_id}", kind=kind_for(row.purpose, item.name),
            client_id=row.client_id, matter_id=row.matter_id, access_scope="matter", path=item.path, revision=item.revision, process=False,
        )  # fmt: skip
        item.source_id, out = source.id, "added"
        cases = [row.matter_id] if row.matter_id else list(db.scalars(select(m.LibraryCase.matter_id).where(m.LibraryCase.link_id == row.id))) if row.purpose == "policy" else []
        for mid in cases:
            ingestion.link_matter(db, source, db.get(m.Matter, mid))  # type: ignore[arg-type]
        enqueue(db, "ingest.process", {"version_id": str(version.id)}, client_id=row.client_id, matter_id=row.matter_id, idempotency_key=f"ingest:{version.id}")
    else:
        version, created = ingestion.add_version(db, source, ingestion.bytes_io(data), item.name, revision=item.revision)
        source.path, source.title = item.path, item.name
        out = "updated" if created else None
        _bring_back(db, item)
        if not created:
            ingestion._filed(db, version)
    item.version_id = version.id
    return out
