"""Stands in for the local model. It answers from rules over made-up sentences, so it shows what Stratum does with an answer, not how good a model is."""

from __future__ import annotations

import html
import re
from typing import Any

SOURCE = re.compile(r'<source id="([^"]+)" title="([^"]*)">\n(.*?)\n</source>', re.S)


class Reader:
    def __init__(self) -> None:
        self.seen: list[str] = []  # Everything that was sent to the model.
        self.items: list[dict[str, Any]] = []  # {"quote": ..., "kind": ...}: suggested whenever the quotation is in a part.
        self.questions: list[dict[str, Any]] = []  # {"quote": ..., "question": ...}
        self.conflicts: list[tuple[str, str, str]] = []
        self.invented: list[dict[str, Any]] = []  # Added to every answer about an issue.
        self.matches: list[dict[str, Any]] = []
        self.moments: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = []
        self.types: dict[str, str] = {}
        self.events: list[str] = []  # Findings with these words are about the events.
        self.starts: list[str] = []  # Words that give the start of a policy.
        self.before: Any = None  # Called before each answer, to change something meanwhile.

    def __call__(self, body: dict[str, Any]) -> Any:
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        self.seen.append(user)
        if self.before:
            self.before()
        sources = [(a, html.unescape(t), html.unescape(x)) for a, t, x in SOURCE.findall(user)]

        def at(quote: str) -> str | None:
            return next((a for a, _, x in sources if quote in x), None)

        if "read one part of one document" in system:
            kind = next((v for k, v in self.types.items() if any(k in t for _, t, _ in sources)), "unknown")
            return {"document_type": kind, "items": [{"text": x.get("text", x["quote"]), "claim": True, "ref": at(x["quote"]), **x} for x in self.items if at(x["quote"])]}
        if "write questions that the chair" in system:
            return {"questions": [{"ref": at(q["quote"]), **q} for q in self.questions if at(q["quote"])] + self.invented,
                    "conflicts": [{"question": q, "ref_a": at(a), "quote_a": a, "ref_b": at(b), "quote_b": b} for a, b, q in self.conflicts if at(a) and at(b)]}  # fmt: skip
        if "find where planned questions" in system:
            shown = next(x for a, _, x in sources if a == "transcript")
            planned = dict(re.findall(r"^(Q\d+): (.*)$", next(x for a, _, x in sources if a == "questions"), re.M))
            out = []
            for x in self.matches:
                number = next((k for k, v in planned.items() if x["about"] in v), None)
                if number and all(re.search(rf"^{re.escape(r)} ", shown, re.M) for r in [*x["asked"], *x["answer"]] if not x.get("invented")):
                    out.append({"question": number, "status": x["status"], "asked": x["asked"], "answer": x["answer"]})
            return {"matches": out, "moments": [x for x in self.moments if re.search(rf"^{re.escape(x['line'])} ", shown, re.M)]}
        if "answer one question about this case" in system:
            return {"answer": [{"claim": True, "ref": at(x["quote"]) or "E99.1", **x} for x in self.answers], "missing": ["Who signed the note"]}
        if "find dates in an HR case" in system:
            return {"events": [a for a, _, x in sources if a.startswith("F") and any(e in x for e in self.events)], "policies": [{"ref": at(q), "quote": q} for q in self.starts if at(q)]}
        raise AssertionError(system[-300:])
