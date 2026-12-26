"""Structured document content (TipTap JSON): text, variables, comparison and Word output."""

from __future__ import annotations

import difflib
import io
import re
from collections.abc import Iterator
from typing import Any

from ..errors import invalid

VARIABLE = re.compile(r"\{\{\s*([a-z][a-z0-9_]{0,59})\s*\}\}")
BLOCKS = {"paragraph", "heading", "bulletList", "orderedList", "listItem", "blockquote", "horizontalRule", "table", "tableRow", "tableCell", "tableHeader", "codeBlock"}
INLINE = {"text", "hardBreak"}
MARKS = {"bold", "italic", "underline", "strike", "code", "link"}


def validate(node: Any, depth: int = 0) -> None:
    """Accept only the editor's own node types, so stored content is never raw HTML."""
    if depth > 30 or not isinstance(node, dict):
        raise invalid("The document content is not valid", content="Invalid structure")
    kind = node.get("type")
    if depth == 0:
        if kind != "doc":
            raise invalid("The document content is not valid", content="Must be a document")
    elif kind not in BLOCKS | INLINE:
        raise invalid("The document contains unsupported content", content=f"Unsupported: {str(kind)[:40]}")
    if kind == "text" and not isinstance(node.get("text"), str):
        raise invalid("The document content is not valid", content="Invalid text")
    for mark in node.get("marks", []):
        if not isinstance(mark, dict) or mark.get("type") not in MARKS:
            raise invalid("The document contains unsupported formatting", content="Unsupported formatting")
        href = (mark.get("attrs") or {}).get("href", "")
        if mark["type"] == "link" and not re.match(r"^(https?://|mailto:)", href or ""):
            raise invalid("Links must start with https:// or mailto:", content="Unsafe link")
    for child in node.get("content", []):
        validate(child, depth + 1)


def doc(*paragraphs: str) -> dict[str, Any]:
    return {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": p}] if p else []} for p in paragraphs]}


def from_text(text: str) -> dict[str, Any]:
    out: list[dict[str, Any]] = []
    for line in text.splitlines():
        found = re.match(r"^(#{1,3})\s+(.+)$", line)
        if found:
            out.append({"type": "heading", "attrs": {"level": len(found.group(1))}, "content": [{"type": "text", "text": found.group(2)}]})
        else:
            out.append({"type": "paragraph", "content": [{"type": "text", "text": line}] if line.strip() else []})
    return {"type": "doc", "content": out or [{"type": "paragraph"}]}


def inline_text(node: dict[str, Any]) -> str:
    if node.get("type") == "text":
        return node["text"]
    if node.get("type") == "hardBreak":
        return "\n"
    return "".join(inline_text(c) for c in node.get("content", []))


def lines(node: dict[str, Any]) -> Iterator[str]:
    kind = node.get("type")
    if kind in ("paragraph", "heading", "codeBlock"):
        yield inline_text(node)
    elif kind == "tableRow":
        yield " | ".join(" ".join(lines(c)) for c in node.get("content", []))
    else:
        for child in node.get("content", []):
            yield from lines(child)


def text_of(content: dict[str, Any]) -> str:
    return "\n".join(lines(content))


def variables_in(content: dict[str, Any]) -> list[str]:
    return list(dict.fromkeys(VARIABLE.findall(text_of(content))))


def fill(node: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """Replace variables. A missing one stays visible instead of disappearing."""
    if node.get("type") == "text":
        return {**node, "text": VARIABLE.sub(lambda x: str(values[x.group(1)]) if str(values.get(x.group(1)) or "").strip() else f"[MISSING: {x.group(1)}]", node["text"])}
    if "content" in node:
        return {**node, "content": [fill(c, values) for c in node["content"]]}
    return node


def missing(names: list[str], values: dict[str, Any]) -> list[str]:
    return [n for n in names if not str(values.get(n) or "").strip()]


def compare(before: str, after: str) -> list[dict[str, Any]]:
    """Paragraph comparison with word-level detail inside changed paragraphs."""
    a, b = before.splitlines(), after.splitlines()
    out: list[dict[str, Any]] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            out += [{"op": "same", "text": t} for t in a[i1:i2]]
            continue
        old, new = a[i1:i2], b[j1:j2]
        for x, y in zip(old, new, strict=False):
            wa, wb = re.findall(r"\s+|\S+", x), re.findall(r"\s+|\S+", y)
            parts = []
            for o, p1, p2, q1, q2 in difflib.SequenceMatcher(None, wa, wb, autojunk=False).get_opcodes():
                if o == "equal":
                    parts.append({"op": "same", "text": "".join(wa[p1:p2])})
                else:
                    if p2 > p1:
                        parts.append({"op": "removed", "text": "".join(wa[p1:p2])})
                    if q2 > q1:
                        parts.append({"op": "added", "text": "".join(wb[q1:q2])})
            out.append({"op": "changed", "parts": parts})
        out += [{"op": "removed", "text": t} for t in old[len(new) :]] + [{"op": "added", "text": t} for t in new[len(old) :]]
    return out


def to_docx(content: dict[str, Any], title: str, watermark: str | None = None) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    d = Document()
    d.core_properties.title, d.core_properties.author = title, "Stratum"
    base = d.styles["Normal"]
    base.font.name, base.font.size = "Source Serif 4", Pt(11)
    base.paragraph_format.space_after = Pt(8)
    for level, size in ((1, 18), (2, 14), (3, 12)):
        style = d.styles[f"Heading {level}"]
        style.font.name, style.font.size, style.font.color.rgb = "Source Serif 4", Pt(size), RGBColor(0x14, 0x2B, 0x28)
    if watermark:
        p = d.sections[0].header.paragraphs[0]
        run = p.add_run(watermark)
        run.bold, run.font.color.rgb = True, RGBColor(0xA0, 0x2A, 0x2A)
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def runs(p: Any, node: dict[str, Any]) -> None:
        for c in node.get("content", []):
            if c["type"] == "hardBreak":
                p.add_run().add_break()
                continue
            r = p.add_run(c.get("text", ""))
            for mark in c.get("marks", []):
                kind = mark["type"]
                if kind == "bold":
                    r.bold = True
                elif kind == "italic":
                    r.italic = True
                elif kind == "underline":
                    r.underline = True
                elif kind == "strike":
                    r.font.strike = True
                elif kind == "code":
                    r.font.name = "IBM Plex Mono"
                elif kind == "link":
                    r.underline = True
                    p.add_run(f" ({mark['attrs']['href']})")

    def block(target: Any, node: dict[str, Any], style: str | None = None) -> None:
        kind = node["type"]
        if kind in ("paragraph", "codeBlock"):
            runs(target.add_paragraph(style=style), node)
        elif kind == "heading":
            level = min(3, max(1, (node.get("attrs") or {}).get("level", 1)))
            runs(target.add_paragraph(style=f"Heading {level}"), node)
        elif kind in ("bulletList", "orderedList"):
            name = "List Bullet" if kind == "bulletList" else "List Number"
            for item in node.get("content", []):
                for child in item.get("content", []):
                    block(target, child, name if child["type"] == "paragraph" else None)
        elif kind == "blockquote":
            for child in node.get("content", []):
                block(target, child, "Quote" if child["type"] == "paragraph" else None)
        elif kind == "horizontalRule":
            target.add_paragraph("―" * 20).alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif kind == "table":
            rows = node.get("content", [])
            width = max((sum((c.get("attrs") or {}).get("colspan", 1) for c in r.get("content", [])) for r in rows), default=1)
            table = d.add_table(rows=len(rows), cols=width, style="Table Grid")
            for i, r in enumerate(rows):
                column = 0
                for c in r.get("content", []):
                    cell = table.cell(i, column)
                    cell.paragraphs[0].text = ""
                    for n, child in enumerate(c.get("content", [])):
                        if n == 0 and child["type"] == "paragraph":
                            runs(cell.paragraphs[0], child)
                        elif child["type"] != "table":
                            block(cell, child)
                    if c["type"] == "tableHeader":
                        for run in cell.paragraphs[0].runs:
                            run.bold = True
                    column += (c.get("attrs") or {}).get("colspan", 1)

    for node in content.get("content", []):
        block(d, node)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def from_docx_pages(pages: list[dict[str, Any]]) -> dict[str, Any]:
    return from_text("\n".join(p["text"] for p in pages))
