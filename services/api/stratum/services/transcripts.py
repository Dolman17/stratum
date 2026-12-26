"""Parse transcript files into timed segments. Speaker names in a file are labels, not confirmed identities."""

from __future__ import annotations

import html
import re
from typing import Any

from ..errors import invalid

TIME = r"(?:(\d{1,3}):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
CUE = re.compile(rf"{TIME}\s*-->\s*{TIME}")
SPEAKER = re.compile(r"^\s*([A-Z][\w .'’()-]{0,60}?)\s*:\s+(.+)$", re.S)
STAMP = re.compile(r"^\s*[\[(]?(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[\])]?\s*(.*)$")
UNCLEAR = re.compile(r"\[(?:inaudible|unclear|crosstalk)[^\]]*\]", re.I)


def _ms(groups: tuple[str | None, ...]) -> int:
    h, mi, s, f = groups
    return ((int(h or 0) * 60 + int(mi or 0)) * 60 + int(s or 0)) * 1000 + int((f or "0").ljust(3, "0"))


def _segment(start: int, end: int, speaker: str | None, text: str) -> dict[str, Any]:
    return {"start_ms": start, "end_ms": max(end, start), "speaker": speaker, "text": text.strip(), "confidence": None, "flag": "inaudible" if UNCLEAR.search(text) else None}


def parse_cues(text: str) -> list[dict[str, Any]]:
    """WebVTT and SubRip."""
    out = []
    for block in re.split(r"\r?\n\s*\r?\n", text.replace("\ufeff", "")):
        found = CUE.search(block)
        if not found:
            continue
        g = found.groups()
        body = block[found.end() :].split("\n", 1)
        content = body[1].strip() if len(body) > 1 else ""
        for name, words in re.findall(r"<v(?:\.[^ >]*)?\s+([^>]+)>(.*?)(?=<v[ .]|</v>|$)", content, re.S) or [(None, content)]:
            words = html.unescape(re.sub(r"<[^>]+>", "", words)).replace("\r", "")
            words = " ".join(words.split())
            if name is None and (s := SPEAKER.match(words)):
                name, words = s.groups()
            if words:
                out.append(_segment(_ms(g[:4]), _ms(g[4:]), html.unescape(name).strip() if name else None, words))
    return out


def parse_plain(text: str) -> list[dict[str, Any]]:
    """Plain text with optional [hh:mm:ss] stamps and 'Name: words' lines."""
    out: list[dict[str, Any]] = []
    at = 0
    for line in text.replace("\ufeff", "").splitlines():
        if not line.strip():
            continue
        stamped = STAMP.match(line)
        if stamped:
            at = _ms((*stamped.groups()[:3], "0"))
            line = stamped.group(4)
            if not line.strip():
                continue
        found = SPEAKER.match(line)
        name, words = found.groups() if found else (None, line)
        if found is None and out and not stamped:
            out[-1]["text"] += " " + words.strip()
            continue
        out.append(_segment(at, at, name, words))
    for a, b in zip(out, out[1:], strict=False):
        a["end_ms"] = max(a["start_ms"], b["start_ms"])
    return out


def parse(filename: str, text: str) -> list[dict[str, Any]]:
    ext = filename.lower().rsplit(".", 1)[-1]
    out = parse_cues(text) if ext in ("vtt", "srt") or "-->" in text[:4000] else parse_plain(text)
    if not out:
        raise invalid("No transcript text was found in that file", file="Empty transcript")
    return out
