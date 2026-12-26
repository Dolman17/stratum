"""Check model output against the sources that were actually supplied."""

from __future__ import annotations

import re
from typing import Any

import jsonschema

from ..services.evidence import quote_present
from .prompts import SCHEMA

DECISION = re.compile(
    r"\b(should|must|ought to|recommend(?:s|ed)?(?: that)?)\b[^.\n]{0,60}\b(be )?(dismiss(?:ed|al)?|sack(?:ed)?|terminated|found guilty|(?:a |given a )?(?:(?:first|final|written|formal) )+warning|summary dismissal|demot(?:ed?|ion))\b", re.I
)  # fmt: skip
CREDIBILITY = re.compile(r"\bcredib(?:le|ility)\b[^.\n]{0,40}(\d+\s*(?:/|out of|%)|\bscore|\brating|\bhigh\b|\blow\b)|\b(?:score|rating)\b[^.\n]{0,30}\bcredibility\b|\b(?:is|was|appears) (?:lying|a liar|dishonest)\b", re.I)


# Models often copy the time from a transcript line but leave out the speaker label that follows it.
LINE_TIME = re.compile(r"^\s*\[\d{1,2}:\d{2}(?::\d{2})?\]\s*")


def validate(data: Any) -> dict[str, Any]:
    jsonschema.validate(data, SCHEMA)
    return {k: data[k] for k in SCHEMA["properties"]}


def check(output: dict[str, Any], sources: dict[str, str]) -> tuple[dict[str, Any], int, list[str]]:
    """Mark each claim as supported or not. ``sources`` maps reference to the supplied text."""
    rejected = 0

    def citations(entry: dict[str, Any]) -> list[dict[str, Any]]:
        nonlocal rejected
        good = []
        for c in entry.get("citations", []):
            ref = c["ref"].strip().strip("[]")
            words = LINE_TIME.sub("", c["quote"]).strip()  # Only the time goes. A wrong speaker or a changed word still fails.
            if ref in sources and quote_present(words, sources[ref]):
                good.append({"ref": ref, "quote": words})
            else:
                rejected += 1
        return good

    unsupported = 0
    out = {**output}
    for key in ("claims", "items", "conflicts"):
        rows = []
        for entry in output.get(key, []):
            good = citations(entry)
            row = {**entry, "citations": good, "supported": bool(good)}
            if key == "claims" and not good:
                unsupported += 1
            rows.append(row)
        out[key] = rows
    warnings = []
    if rejected:
        warnings.append(f"{rejected} citation(s) did not match the supplied sources and were removed")
    if unsupported:
        warnings.append(f"{unsupported} claim(s) have no supporting source and are labelled unsupported")
    text = " ".join([out.get("summary", ""), out.get("draft", ""), *(c["text"] for c in out["claims"]), *(c["text"] for c in out["items"])])
    if DECISION.search(text):
        warnings.append("The text appears to suggest an employment decision. That decision is for the responsible person")
    if CREDIBILITY.search(text):
        warnings.append("The text appears to assess someone's credibility. Do not rely on it")
    return out, unsupported, warnings


def merge(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine staged outputs without losing or inventing anything."""
    out: dict[str, Any] = {"summary": "\n\n".join(p["summary"] for p in parts if p["summary"]), "draft": "\n\n".join(p["draft"] for p in parts if p["draft"])}
    for key in ("claims", "items", "conflicts", "gaps"):
        seen, rows = set(), []
        for p in parts:
            for entry in p[key]:
                mark = entry if isinstance(entry, str) else (entry.get("text") or entry.get("description"))
                if mark not in seen:
                    seen.add(mark)
                    rows.append(entry)
        out[key] = rows
    return out
