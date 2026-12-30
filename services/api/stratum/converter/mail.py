"""Outlook messages, and the files inside a message or a ZIP. Runs only inside the isolated converter.

What is unpacked leaves here as a new, plain ZIP: numbered parts and a list. Names inside the original are only text in that list."""

from __future__ import annotations

import io
import json
import re
import zipfile
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Any

from .core import MSG, ZIP, ConversionError, check_archive, decode, html_text

MAX_PARTS = 500
MAX_PART = 200 * 1024 * 1024
MAX_TOTAL = 300 * 1024 * 1024


def _open(path: Path) -> Any:
    import olefile

    try:
        ole = olefile.OleFileIO(str(path))
    except Exception as exc:
        raise ConversionError("The Outlook message could not be opened") from exc
    if not ole.exists("__properties_version1.0"):
        ole.close()
        raise ConversionError("This is not an Outlook message")
    return ole


def _value(ole: Any, folder: list[str], tag: str) -> str:
    """A text property: Unicode first, then the older one-byte form."""
    for kind, encoding in (("001F", "utf-16-le"), ("001E", "cp1252")):
        name = [*folder, f"__substg1.0_{tag}{kind}"]
        if ole.exists(name):
            return ole.openstream(name).read(20_000_000).decode(encoding, "replace").rstrip("\0")
    return ""


def _binary(ole: Any, folder: list[str], tag: str) -> bytes | None:
    name = [*folder, f"__substg1.0_{tag}0102"]
    return ole.openstream(name).read(MAX_PART + 1) if ole.exists(name) else None


def read_msg(path: Path) -> dict[str, str]:
    ole = _open(path)
    try:
        subject, sender = _value(ole, [], "0037"), _value(ole, [], "0C1A")
        address = _value(ole, [], "5D01") or _value(ole, [], "0C1F")
        to, cc = _value(ole, [], "0E04"), _value(ole, [], "0E03")
        headers = _value(ole, [], "007D")
        found = re.search(r"^Date:\s*(.+)$", headers, re.M)
        sent = found.group(1).strip() if found else ""
        text = _value(ole, [], "1000")
        if not text.strip():
            html = _binary(ole, [], "1013")
            text = html_text(decode(html)) if html else ""
        who = f"{sender} <{address}>" if address and address != sender else sender
        rows = (("From", who), ("To", to), ("Cc", cc), ("Date", sent), ("Subject", subject))
        return {"head": "\n".join(f"{k}: {v}" for k, v in rows if v), "text": text.replace("\r\n", "\n"), "subject": subject, "sent": sent, "from": who}
    finally:
        ole.close()


def _msg_parts(path: Path) -> list[tuple[str, bytes]]:
    ole = _open(path)
    try:
        folders = sorted({entry[0] for entry in ole.listdir() if entry[0].startswith("__attach_version1.0_#")})
        out = []
        for n, folder in enumerate(folders[: MAX_PARTS + 1]):
            data = _binary(ole, [folder], "3701")
            if data:
                out.append((_value(ole, [folder], "3707") or _value(ole, [folder], "3704") or f"attachment-{n + 1}", data))
        return out
    finally:
        ole.close()


def _eml_parts(path: Path) -> list[tuple[str, bytes]]:
    msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    out = []
    for n, part in enumerate(msg.iter_attachments()):
        if part.get_content_type() == "message/rfc822":
            inner = part.get_payload(0)
            data: Any = inner.as_bytes() if hasattr(inner, "as_bytes") else b""
            name = part.get_filename() or f"message-{n + 1}.eml"
        else:
            data, name = part.get_payload(decode=True), part.get_filename() or f"attachment-{n + 1}"
        if isinstance(data, bytes) and data:
            out.append((name, data))
    return out


def unpack(path: Path, mime: str) -> bytes:
    """A plain ZIP of numbered parts, with index.json: name, size, and why a part was left out."""
    index: list[dict[str, Any]] = []
    target, total = io.BytesIO(), 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as out:

        def add(name: str, data: bytes) -> None:
            nonlocal total
            if len(index) >= MAX_PARTS:
                raise ConversionError(f"There are more than {MAX_PARTS} files inside")
            total += len(data)
            if total > MAX_TOTAL:
                raise ConversionError("The files inside are too large together")
            row: dict[str, Any] = {"name": name[:500], "size": len(data)}
            if len(data) > MAX_PART:
                row["skipped"] = "Larger than 200 MB"
            else:
                row["part"] = f"{len(index):04d}"
                out.writestr(row["part"], data)
            index.append(row)

        if mime == ZIP:
            check_archive(path)
            with zipfile.ZipFile(path) as z:
                for info in z.infolist():
                    if info.is_dir() or info.filename.startswith("__MACOSX/") or info.filename.endswith(".DS_Store"):
                        continue
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        index.append({"name": info.filename[:500], "size": 0, "skipped": "A link to another place, not a file"})
                        continue
                    with z.open(info) as fh:  # The stated size may be false, so what is read is counted.
                        add(info.filename.replace("\\", "/"), fh.read(MAX_PART + 1))
        else:
            for name, data in _msg_parts(path) if mime == MSG else _eml_parts(path):
                add(name, data)
        out.writestr("index.json", json.dumps(index))
    return target.getvalue()
