"""Legal knowledge from official sources: fetch, version, compare and search."""

from __future__ import annotations

import difflib
import hashlib
import ipaddress
import re
import socket
import time
import uuid
from datetime import date, timedelta
from typing import Any
from urllib import robotparser
from urllib.parse import urljoin, urlsplit

import httpx
from defusedxml import ElementTree
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import models as m
from ..converter.core import html_text
from ..db import outside
from ..errors import ApiError, invalid
from ..events import emit
from ..integrations.base import http
from ..jobs import Permanent, Retry, enqueue, job
from .search import terms

HOSTS = {
    "www.legislation.gov.uk": "legislation.gov.uk", "www.gov.uk": "GOV.UK", "www.acas.org.uk": "Acas", "www.equalityhumanrights.com": "EHRC",
    "caselaw.nationalarchives.gov.uk": "The National Archives, Find Case Law", "assets.publishing.service.gov.uk": "GOV.UK", "www.judiciary.uk": "Courts and Tribunals Judiciary",
    "www.nidirect.gov.uk": "nidirect", "www.lra.org.uk": "Labour Relations Agency",
}  # fmt: skip
AGENT = "StratumResearch/1.0 (personal research tool; low volume)"
MAX_BYTES = 15 * 1024 * 1024
PAUSE = 2.0
_robots: dict[str, robotparser.RobotFileParser] = {}


class Unavailable(Exception):
    pass


# --- Safe fetching ----------------------------------------------------------------------------------------------
def check_url(url: str) -> str:
    """HTTPS, an official host, and an address on the public internet."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS or parts.port not in (None, 443) or parts.username or parts.password:
        raise invalid("Use an https address on a supported official site, or import the text by hand", url="Not a supported source")
    return parts.hostname


def check_address(host: str) -> None:
    try:
        found = {i[4][0] for i in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except OSError as exc:
        raise Unavailable("The site could not be found") from exc
    if any(not ipaddress.ip_address(a).is_global for a in found):
        raise Unavailable("The site resolved to a private address, so it was not contacted")


def _allowed(client: httpx.Client, host: str, url: str) -> bool:
    if host not in _robots:
        parser = robotparser.RobotFileParser()
        reply = client.get(f"https://{host}/robots.txt", headers={"User-Agent": AGENT})
        if reply.is_success:
            parser.parse(reply.text.splitlines())
        elif reply.status_code in (401, 403) or reply.status_code >= 500:
            parser.disallow_all = True  # type: ignore[attr-defined]
        else:
            parser.allow_all = True  # type: ignore[attr-defined]
        _robots[host] = parser
        time.sleep(PAUSE)
    return _robots[host].can_fetch(AGENT, url)


def _delay(url: str) -> float:
    """The wait that the site asks for. Doubled, because two workers can run at once."""
    parser = _robots.get(httpx.URL(url).host)
    return 2 * max(PAUSE, float((parser.crawl_delay(AGENT) if parser else None) or 0))


def fetch(url: str, resolve: bool = True) -> tuple[bytes, str]:
    """Only the address is sent. No question, client name or case detail ever leaves the machine."""
    outside()
    try:
        with http(30) as client:
            for _ in range(5):
                host = check_url(url)
                if resolve:
                    check_address(host)
                if not _allowed(client, host, url):
                    raise Unavailable("The site does not allow automated access to this page. Import it by hand")
                with client.stream("GET", url, headers={"User-Agent": AGENT, "Accept": "application/xml, application/json, text/html;q=0.9"}) as reply:
                    if reply.is_redirect:
                        url = urljoin(url, reply.headers["location"])
                        continue
                    if reply.status_code in (404, 410):
                        raise Unavailable("The page no longer exists")
                    if not reply.is_success:
                        raise Unavailable(f"The site returned an error ({reply.status_code})")
                    data = bytearray()
                    for block in reply.iter_bytes():
                        data += block
                        if len(data) > MAX_BYTES:
                            raise Unavailable("The page is too large")
                    return bytes(data), reply.headers.get("content-type", "")
    except httpx.HTTPError as exc:
        raise Unavailable("The site could not be reached") from exc
    except ApiError as exc:
        raise Unavailable("The page moved to an unsupported site") from exc
    raise Unavailable("The page redirects too many times")


# --- Parsing ----------------------------------------------------------------------------------------------------
def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


LABELS = {"section": "s.", "regulation": "reg.", "article": "art.", "rule": "r.", "paragraph": "para."}


def _words(e: Any) -> str:
    return " ".join("".join(e.itertext()).split())


def _label(identifier: str, number: str, heading: str) -> str:
    """section-98 is s. 98; schedule-1-paragraph-4 is Sch. 1 para. 4."""
    parts = identifier.split("-")
    kind = next((LABELS[x] for x in reversed(parts) if x in LABELS), "s.")
    schedule = f"Sch. {parts[1]} " if parts[0] == "schedule" and len(parts) > 2 else ""
    return f"{schedule}{kind} {number} {heading.strip(' .')}".strip()


def _provision(e: Any) -> str:
    """The words of one provision. Its own heading and number are left to the label; the numbers inside it keep their brackets."""
    out: list[str] = []

    def walk(node: Any, top: bool) -> None:
        for child in node:
            kind = _local(child.tag)
            if kind in ("Title", "Pnumber") and top:
                continue
            if kind == "Pnumber":
                out.append(f"\n({_words(child).strip('()')})")
            elif kind == "Text" or not len(child):
                out.append(_words(child))
            elif kind:
                walk(child, top and kind in ("P1", "P1group"))

    walk(e, True)
    return "\n".join(line.strip() for line in " ".join(x for x in out if x).split("\n") if line.strip())


def _pending(root: Any, shown: list[str]) -> str | None:
    """Changes that are made but not yet in the text. The site lists them for the whole Act, so pick out those that touch these provisions."""
    here = wider = 0
    for effect in root.iter():
        if _local(effect.tag) != "UnappliedEffect" or effect.get("RequiresApplied") == "false":
            continue
        target = next((c for c in effect if _local(c.tag) == "AffectedProvisions"), None)
        refs = [r.get("FoundRef") or r.get("Ref") or "" for r in target.iter() if _local(r.tag) == "Section"] if target is not None else []
        ranged = target is None or any(_local(r.tag) == "SectionRange" for r in target.iter())
        if any(ref == x or ref.startswith(f"{x}-") for ref in refs for x in shown):
            here += 1
        elif not refs or ranged:
            wider += 1
    notes = []
    if here:
        notes.append(f"legislation.gov.uk lists {here} change(s) to this text that it has not yet applied")
    if wider:
        notes.append(f"{wider} change(s) to the whole instrument or a range of provisions may also affect it")
    return ". ".join(notes) or None


def parse_legislation(data: bytes) -> dict[str, Any]:
    root = ElementTree.fromstring(data)
    parent = {child: e for e in root.iter() for child in e}

    def inherited(e: Any, name: str) -> str | None:
        """A date or status on the nearest level. The date on the Act itself changes whenever any part of it does."""
        while e is not None and e is not root:
            if e.get(name):
                return str(e.get(name))
            e = parent.get(e)
        return None

    sections: list[dict[str, str]] = []
    shown: list[str] = []
    starts: list[str] = []
    ends: list[str] = []
    prospective = 0
    for e in root.iter():
        if _local(e.tag) != "P1":
            continue
        above = parent.get(e)
        group = above if above is not None and _local(above.tag) == "P1group" else None
        number = next((_words(c) for c in e if _local(c.tag) == "Pnumber"), "")
        heading = next((_words(c) for c in group if _local(c.tag) == "Title"), "") if group is not None else ""
        identifier = e.get("id", "")
        sections.append({"section": _label(identifier, number, heading), "text": _provision(e)})
        shown.append(identifier)
        starts += [x] if (x := inherited(e, "RestrictStartDate")) else []
        ends += [x] if (x := inherited(e, "RestrictEndDate")) else []
        prospective += (inherited(e, "Status") or "").lower() == "prospective"
    if not sections:
        body = next((e for e in root.iter() if _local(e.tag) in ("Body", "Schedules")), root)
        sections = [{"section": "", "text": _words(body)}]
        starts += [x] if (x := root.get("RestrictStartDate")) else []
        ends += [x] if (x := root.get("RestrictEndDate")) else []
    title = next((_words(e) for e in root.iter() if _local(e.tag) == "title"), "")
    notes = [f"{prospective} of these provisions are not yet in force"] if prospective else []
    if note := _pending(root, [x for x in shown if x]):
        notes.append(note)
    return {
        "title": title, "sections": sections,
        # This exact wording applies from the newest change in it until the day before the next one.
        "effective_from": date.fromisoformat(max(starts)) if starts else None,
        "effective_to": date.fromisoformat(min(ends)) - timedelta(days=1) if ends else None, "note": ". ".join(notes) or None,
    }  # fmt: skip


def parse_page(data: bytes, title: str = "") -> dict[str, Any]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(data, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form", "noscript"]):
        tag.decompose()
    title = title or (soup.title.get_text(strip=True) if soup.title else "")
    main = soup.find("main") or soup.find("article") or soup.body or soup
    sections: list[dict[str, str]] = [{"section": "", "text": ""}]
    for e in main.find_all(["h1", "h2", "h3", "p", "li", "td", "th"]):
        if e.find_parent(["li", "p", "td"]):
            continue
        content = " ".join(e.get_text(" ").split())
        if e.name in ("h1", "h2", "h3"):
            sections.append({"section": content[:300], "text": ""})
        elif content:
            sections[-1]["text"] += content + "\n"
    return {"title": title, "sections": [s for s in sections if s["text"].strip()], "effective_from": None, "effective_to": None, "note": None}


def parse_case(data: bytes) -> dict[str, Any]:
    root = ElementTree.fromstring(data)
    name = next((e.get("value", "") for e in root.iter() if _local(e.tag) == "FRBRname"), "")
    decided = next((e.get("date") for e in root.iter() if _local(e.tag) == "FRBRdate" and e.get("name") in ("judgment", "decision")), None)
    sections = []
    for e in root.iter():
        if _local(e.tag) == "paragraph":
            number = next((" ".join("".join(c.itertext()).split()) for c in e if _local(c.tag) == "num"), "")
            sections.append({"section": f"para {number}".strip(" ."), "text": " ".join(" ".join(e.itertext()).split())})
    return {"title": name, "sections": sections or [{"section": "", "text": " ".join(" ".join(root.itertext()).split())}], "effective_from": date.fromisoformat(decided) if decided else None, "effective_to": None, "note": None}


def retrieve(source: m.LegalSource) -> dict[str, Any]:
    host = check_url(source.url)
    base = source.url.split("#")[0].rstrip("/")
    try:
        if host == "www.legislation.gov.uk":
            data, _ = fetch(re.sub(r"/data\.xml$", "", base) + "/data.xml")
            return parse_legislation(data)
        if host == "caselaw.nationalarchives.gov.uk":
            data, _ = fetch(re.sub(r"/data\.xml$", "", base) + "/data.xml")
            return parse_case(data)
        if host == "www.gov.uk" and "/api/content" not in base:
            data, _ = fetch(base.replace("https://www.gov.uk", "https://www.gov.uk/api/content"))
            import json

            page = json.loads(data)
            details = page.get("details", {})
            body = details.get("body") or "".join(f"<h2>{p.get('title', '')}</h2>{p.get('body', '')}" for p in details.get("parts", []))
            if isinstance(body, list):
                body = next((b["content"] for b in body if b.get("content_type") == "text/html"), "")
            if not body:
                raise Unavailable("This GOV.UK page has no readable text. Import it by hand")
            return parse_page(f"<main>{body}</main>".encode(), page.get("title", ""))
        data, kind = fetch(base)
        if "html" not in kind:
            raise Unavailable("This is not a web page. Import the file by hand")
        return parse_page(data)
    except (ElementTree.ParseError, ValueError, KeyError) as exc:
        raise Unavailable("The page could not be read. The site may have changed its format") from exc


# --- Versions and change tracking -------------------------------------------------------------------------------
def newest(db: Session, source_id: uuid.UUID) -> m.LegalVersion | None:
    return db.scalar(select(m.LegalVersion).where(m.LegalVersion.legal_source_id == source_id).order_by(m.LegalVersion.number.desc()).limit(1))


def add_version(db: Session, source: m.LegalSource, parsed: dict[str, Any], retrieval: str) -> tuple[m.LegalVersion, bool]:
    text = "\n\n".join(f"{s['section']}\n{s['text']}".strip() for s in parsed["sections"])
    if not text.strip():
        raise invalid("There is no text to save", text="Empty")
    digest = hashlib.sha256(text.encode()).hexdigest()
    db.execute(select(m.LegalSource.id).where(m.LegalSource.id == source.id).with_for_update())
    previous = newest(db, source.id)
    source.last_checked_at, source.last_error = m.now(), None
    if source.status in ("not_retrieved", "unavailable"):
        source.status = "current"
    if previous and previous.sha256 == digest:
        return previous, False
    row = m.LegalVersion(
        legal_source_id=source.id, number=(previous.number if previous else 0) + 1, sha256=digest, text=text, sections=parsed["sections"], retrieval=retrieval,
        effective_from=parsed.get("effective_from"), effective_to=parsed.get("effective_to"), commencement_note=parsed.get("note"),
    )  # fmt: skip
    db.add(row)
    db.flush()
    n = 0
    for s in parsed["sections"]:
        words = s["text"]
        while words.strip():
            cut = len(words) if len(words) <= 1500 else max(words.rfind(". ", 0, 1500) + 1, words.rfind("\n", 0, 1500), 500)
            db.add(m.LegalChunk(legal_version_id=row.id, ordinal=n, section=s["section"][:300] or None, text=words[:cut].strip()))
            words, n = words[cut:], n + 1
    if previous:
        db.add(track_change(db, source, previous, row))
    db.flush()
    return row, True


def track_change(db: Session, source: m.LegalSource, old: m.LegalVersion, new: m.LegalVersion) -> m.LegalChange:
    """Record what changed and mark affected work for human review. Nothing is rewritten."""
    diff = "\n".join(difflib.unified_diff(old.text.splitlines(), new.text.splitlines(), f"version {old.number}", f"version {new.number}", lineterm="", n=2))
    impact: list[dict[str, str]] = []
    for t in db.scalars(select(m.Template).where(m.Template.legal_source_ids.contains([str(source.id)]), m.Template.archived_at.is_(None))):
        t.needs_review = True
        impact.append({"kind": "template", "id": str(t.id), "title": t.name})
    for a in db.scalars(select(m.Advice).where(m.Advice.citations.contains([{"legal_source_id": str(source.id)}]), m.Advice.approved_at.is_not(None))):
        a.needs_review = True
        impact.append({"kind": "advice", "id": str(a.id), "title": a.question[:120]})
    emit(db, "legal_change", {"source_id": str(source.id)})
    return m.LegalChange(legal_source_id=source.id, from_version_id=old.id, to_version_id=new.id, diff=diff[:500_000], impact=impact)


@job("legal.refresh", "research")
def refresh(db: Session, row: m.Job) -> dict[str, Any]:
    source = db.get(m.LegalSource, uuid.UUID(row.payload["source_id"]))
    if source is None or source.archived_at:
        return {"skipped": True}
    try:
        parsed = retrieve(source)
    except Unavailable as exc:
        db.rollback()
        source = db.get(m.LegalSource, uuid.UUID(row.payload["source_id"]), populate_existing=True)
        assert source is not None
        final = row.attempts >= row.max_attempts
        source.last_error = str(exc)
        if final:
            source.status, source.last_checked_at = "unavailable", m.now()
        db.commit()
        raise (Permanent if final else Retry)(str(exc)) from exc
    version, changed = add_version(db, source, parsed, "fetched")
    if row.payload.get("batch"):
        time.sleep(_delay(source.url))
    return {"changed": changed, "version": version.number}


def due(db: Session) -> list[m.LegalSource]:
    at = m.now()
    return [s for s in db.scalars(select(m.LegalSource).where(m.LegalSource.archived_at.is_(None), m.LegalSource.authority_type != "policy"))
            if s.last_checked_at is None or at - s.last_checked_at > timedelta(days=s.refresh_days)]  # fmt: skip


@job("legal.refresh_due", "research")
def refresh_due(db: Session, row: m.Job) -> dict[str, Any]:
    rows = due(db)
    for s in rows:
        enqueue(db, "legal.refresh", {"source_id": str(s.id), "batch": True}, priority="overnight", max_attempts=3, idempotency_key=f"legal:{s.id}:{m.now().date()}")
    return {"queued": len(rows)}


# --- Research ---------------------------------------------------------------------------------------------------
def applicable(db: Session, source: m.LegalSource, on: date) -> tuple[m.LegalVersion | None, list[str]]:
    versions = list(db.scalars(select(m.LegalVersion).where(m.LegalVersion.legal_source_id == source.id).order_by(m.LegalVersion.number.desc())))
    if not versions:
        return None, ["No text has been retrieved"]
    for v in versions:
        if v.effective_from and v.effective_from <= on and (v.effective_to is None or v.effective_to >= on):
            return v, [] if v is versions[0] else ["A newer version exists. This one applied on the chosen date"]
    undated = next((v for v in versions if v.effective_from is None), None)
    if undated:
        return undated, ["Effective dates are not recorded. Check that this text applied on the chosen date"]
    return None, ["No stored version covers the chosen date"]


def flags_for(source: m.LegalSource, version: m.LegalVersion) -> list[str]:
    out = []
    if source.status == "unavailable":
        out.append(f"The source could not be reached: {source.last_error or 'unknown reason'}. This is the last saved copy")
    if source.status == "superseded":
        out.append("This source is marked as superseded")
    if source.last_checked_at is None or m.now() - source.last_checked_at > timedelta(days=source.refresh_days):
        out.append("Not checked recently, so it may be out of date")
    if version.verified_at is None:
        out.append("Not yet verified by a person")
    if version.commencement_note:
        out.append(version.commencement_note)
    return out


def research(db: Session, question: str, jurisdiction: str, on: date, limit: int = 12) -> dict[str, Any]:
    usable: dict[uuid.UUID, tuple[m.LegalSource, m.LegalVersion, list[str]]] = {}
    left_out = []
    for s in db.scalars(select(m.LegalSource).where(m.LegalSource.archived_at.is_(None))):
        if jurisdiction not in s.jurisdictions:
            left_out.append({"title": s.title, "reason": f"Applies to {', '.join(s.jurisdictions).replace('_', ' ') or 'no recorded jurisdiction'}"})
            continue
        version, notes = applicable(db, s, on)
        if version is None:
            left_out.append({"title": s.title, "reason": notes[0]})
            continue
        usable[version.id] = (s, version, notes + flags_for(s, version))
    words = [re.sub(r"[^a-z0-9]", "", w) for w in terms(question)]
    items: list[dict[str, Any]] = []
    if usable and any(words):
        query = func.to_tsquery("english", " | ".join(w for w in words if w))
        C = m.LegalChunk
        rank = func.ts_rank_cd(C.tsv, query)
        for c in db.scalars(select(C).where(C.legal_version_id.in_(usable), C.tsv.op("@@")(query)).order_by(rank.desc(), C.id).limit(limit)):
            s, v, flags = usable[c.legal_version_id]
            items.append({
                "legal_chunk_id": str(c.id), "legal_source_id": str(s.id), "legal_version_id": str(v.id), "title": s.title, "publisher": s.publisher, "authority_type": s.authority_type,
                "jurisdictions": s.jurisdictions, "section": c.section, "text": c.text, "url": s.url, "effective_from": v.effective_from.isoformat() if v.effective_from else None,
                "effective_to": v.effective_to.isoformat() if v.effective_to else None, "retrieved_at": v.retrieved_at.isoformat(), "last_checked_at": s.last_checked_at.isoformat() if s.last_checked_at else None,
                "flags": flags,
            })  # fmt: skip
    order = {k: i for i, k in enumerate(("legislation", "case_law", "statutory_code", "guidance", "policy", "recommendation"))}
    items.sort(key=lambda i: order[i["authority_type"]])
    warnings = []
    if not items:
        warnings.append("No stored legal source answers this question. Add an official source, or get specialist advice")
    if items and not any(i["authority_type"] in ("legislation", "case_law", "statutory_code") for i in items):
        warnings.append("Only guidance was found. It does not have the force of law")
    return {"items": items, "left_out": left_out, "warnings": warnings, "searched_at": m.now().isoformat()}


def policies(db: Session, client_id: uuid.UUID, on: date) -> list[dict[str, Any]]:
    V, P = m.ClientPolicyVersion, m.ClientPolicy
    rows = db.execute(select(V, P).join(P, P.id == V.policy_id).where(V.client_id == client_id, V.archived_at.is_(None), P.archived_at.is_(None), V.effective_from <= on, or_(V.effective_to.is_(None), V.effective_to >= on)).order_by(P.title, V.number.desc()))
    return [{"title": p.title, "version": v.number, "effective_from": v.effective_from.isoformat(), "approved": v.approved_at is not None, "source_version_id": str(v.source_version_id)} for v, p in rows]


def manual_text(raw: str) -> dict[str, Any]:
    return parse_page(raw.encode()) if "<" in raw and "</" in raw else {"title": "", "sections": [{"section": "", "text": html_text(raw) if "<" in raw else raw}], "effective_from": None, "effective_to": None, "note": None}
