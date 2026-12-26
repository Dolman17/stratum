"""Parsing of untrusted files. Runs only inside the isolated subprocess or container, never in the API process."""

from __future__ import annotations

import csv
import io
import re
import subprocess  # noqa: S404
import tempfile
import zipfile
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Any

MAX_TEXT = 20_000_000
MAX_PAGES = 5000
MAX_UNZIPPED = 500 * 1024 * 1024
MAX_RATIO = 200
MAX_MEMBERS = 10_000

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
OFFICE = {DOCX: ".docx", XLSX: ".xlsx", PPTX: ".pptx"}


class ConversionError(Exception):
    """Message is safe to show to the user."""


def check_archive(path: Path) -> None:
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) > MAX_MEMBERS:
                raise ConversionError("The file contains too many parts")
            total = sum(i.file_size for i in infos)
            packed = max(1, sum(i.compress_size for i in infos))
            if total > MAX_UNZIPPED or (total > 10_000_000 and total / packed > MAX_RATIO):
                raise ConversionError("The file expands to an unsafe size")
            for i in infos:
                name = i.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    raise ConversionError("The file contains unsafe paths")
                if i.flag_bits & 1:
                    raise ConversionError("The file is password protected")
    except zipfile.BadZipFile as exc:
        raise ConversionError("The file is damaged") from exc


def _pdf(path: Path) -> list[dict[str, Any]]:
    import pymupdf

    try:
        doc = pymupdf.open(path, filetype="pdf")
    except Exception as exc:
        raise ConversionError("The PDF could not be opened") from exc
    with doc:
        if doc.needs_pass:
            raise ConversionError("The PDF is password protected")
        if doc.page_count > MAX_PAGES:
            raise ConversionError("The PDF has too many pages")
        return [{"page": i + 1, "text": doc[i].get_text("text", sort=True)} for i in range(doc.page_count)]


def _docx(path: Path) -> list[dict[str, Any]]:
    from docx import Document
    from docx.table import Table

    try:
        doc = Document(str(path))
    except Exception as exc:
        raise ConversionError("The Word document could not be opened") from exc
    parts = []
    for block in doc.iter_inner_content():
        if isinstance(block, Table):
            parts += [" | ".join(c.text.strip() for c in row.cells) for row in block.rows]
        else:
            parts.append(block.text)
    return [{"page": None, "text": "\n".join(parts)}]


def _xlsx(path: Path) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    try:
        book = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise ConversionError("The spreadsheet could not be opened") from exc
    out = []
    for index, sheet in enumerate(book.worksheets):
        rows, size = [f"Sheet: {sheet.title}"], 0
        for row in sheet.iter_rows(values_only=True):
            line = " | ".join("" if v is None else str(v) for v in row).strip(" |")
            if line:
                rows.append(line)
                size += len(line)
            if size > MAX_TEXT // 10:
                rows.append("[Remaining rows were not extracted]")
                break
        out.append({"page": index + 1, "text": "\n".join(rows)})
    return out


def _pptx(path: Path) -> list[dict[str, Any]]:
    from defusedxml import ElementTree

    out: list[dict[str, Any]] = []
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        for name in sorted(names, key=lambda n: int(re.findall(r"\d+", n)[0])):
            tree = ElementTree.fromstring(z.read(name))
            text = "\n".join(e.text for e in tree.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}t") if e.text)
            out.append({"page": len(out) + 1, "text": text})
    return out


def html_text(html: str) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "template", "svg"]):
        tag.decompose()
    for tag in soup(["p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section"]):
        tag.append("\n")
    return re.sub(r"\n[ \t\n]*\n", "\n\n", re.sub(r"[ \t]+", " ", soup.get_text())).strip()


def decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _email(path: Path) -> list[dict[str, Any]]:
    msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    head = "\n".join(f"{h}: {msg[h]}" for h in ("From", "To", "Cc", "Date", "Subject") if msg[h])
    body = msg.get_body(preferencelist=("plain", "html"))
    text = ""
    if body is not None:
        content = body.get_content()
        text = html_text(content) if body.get_content_type() == "text/html" else content
    return [{"page": None, "text": f"{head}\n\n{text}"}]


def extract(path: Path, mime: str) -> list[dict[str, Any]]:
    if mime in OFFICE:
        check_archive(path)
    if mime == "application/pdf":
        pages = _pdf(path)
    elif mime == DOCX:
        pages = _docx(path)
    elif mime == XLSX:
        pages = _xlsx(path)
    elif mime == PPTX:
        pages = _pptx(path)
    elif mime == "message/rfc822":
        pages = _email(path)
    elif mime == "text/html":
        pages = [{"page": None, "text": html_text(decode(path.read_bytes()))}]
    elif mime == "text/csv":
        rows = csv.reader(io.StringIO(decode(path.read_bytes())))
        pages = [{"page": None, "text": "\n".join(" | ".join(r) for r in rows)}]
    elif mime.startswith("text/"):
        pages = [{"page": None, "text": decode(path.read_bytes())}]
    else:
        raise ConversionError("Text cannot be extracted from this file type")
    total = 0
    for p in pages:
        p["text"] = p["text"].replace("\x00", "")
        total += len(p["text"])
    if total > MAX_TEXT:
        raise ConversionError("The file contains too much text to index safely")
    return pages


def text_to_pdf(text: str, title: str = "") -> bytes:
    import pymupdf

    doc = pymupdf.open()
    lines: list[str] = []
    font = pymupdf.Font("helv")
    for raw in ([title, ""] if title else []) + text.splitlines():
        line = "".join(c if c == "\t" or ord(c) >= 32 else " " for c in raw).replace("\t", "    ")
        while font.text_length(line, 10) > 480:
            cut = max(1, int(len(line) * 480 / font.text_length(line, 10)))
            space = line.rfind(" ", 1, cut)
            cut = space if space > 0 else cut
            lines.append(line[:cut])
            line = line[cut:].lstrip()
        lines.append(line)
    for start in range(0, max(1, len(lines)), 52):
        page = doc.new_page(width=595, height=842)
        for i, line in enumerate(lines[start : start + 52]):
            if line:
                page.insert_text((57, 62 + i * 14), line, fontsize=10, fontname="helv")
    return doc.tobytes(garbage=3, deflate=True)


def to_pdf(path: Path, mime: str) -> bytes:
    if mime == "application/pdf":
        data = path.read_bytes()
        _pdf(path)
        return data
    if mime in ("image/png", "image/jpeg"):
        import pymupdf

        with pymupdf.open(path) as image:
            source = pymupdf.open("pdf", image.convert_to_pdf())
        out = pymupdf.open()
        page = out.new_page(width=595, height=842)
        page.show_pdf_page(pymupdf.Rect(40, 40, 555, 802), source, 0)
        return out.tobytes(garbage=3, deflate=True)
    if mime in OFFICE:
        check_archive(path)
        with tempfile.TemporaryDirectory() as tmp:
            source_path = Path(tmp) / f"in{OFFICE[mime]}"
            source_path.write_bytes(path.read_bytes())
            subprocess.run(  # noqa: S603
                ["soffice", "--headless", "--norestore", "--nolockcheck", f"-env:UserInstallation=file://{tmp}/profile",  # noqa: S607
                 "--convert-to", "pdf", "--outdir", tmp, str(source_path)],
                check=False, capture_output=True, timeout=110,
            )  # fmt: skip
            result = Path(tmp) / "in.pdf"
            if not result.exists():
                raise ConversionError("The document could not be converted to PDF")
            return result.read_bytes()
    return text_to_pdf("\n\n".join(p["text"] for p in extract(path, mime)))
