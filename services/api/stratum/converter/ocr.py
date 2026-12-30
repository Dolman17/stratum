"""Text recognition for pictures and scanned pages, with Tesseract. Runs only inside the isolated converter."""

from __future__ import annotations

import csv
import io
import shutil
import subprocess  # noqa: S404
import tempfile
from pathlib import Path
from typing import Any

from .core import ConversionError

DPI = 200
MAX_PIXELS = 40_000_000


def recognise(path: Path, mime: str, pages: list[int]) -> list[dict[str, Any]]:
    import pymupdf

    if not shutil.which("tesseract"):
        raise ConversionError("Text recognition is not installed on the server, so this picture could not be read")
    out = []
    try:
        doc = pymupdf.open(path, filetype={"image/png": "png", "image/jpeg": "jpeg"}.get(mime, "pdf"))
        doc.load_page(0)  # A damaged picture is only noticed here.
    except Exception as exc:
        raise ConversionError("The picture could not be opened") from exc
    with doc:
        for number in pages:
            page = doc[number - 1]
            scale = DPI / 72 if mime == "application/pdf" else 1.0
            area = page.rect.width * page.rect.height * scale * scale
            scale = scale * min(1.0, (MAX_PIXELS / area) ** 0.5) if area else scale
            image = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY, alpha=False)
            out.append(_page(image.tobytes("png"), number, scale, page.rect.width, page.rect.height))
    return out


def picture(path: Path, number: int) -> bytes:
    """One page of a PDF as a picture, to show where a quoted passage stands."""
    import pymupdf

    try:
        with pymupdf.open(path, filetype="pdf") as doc:
            page = doc[number - 1]
            scale = min(2.0, 1800 / max(page.rect.width, page.rect.height, 1))
            return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
    except Exception as exc:
        raise ConversionError("This page could not be shown") from exc


def _page(png: bytes, number: int, scale: float, width: float, height: float) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile(suffix=".png") as fh:
        fh.write(png)
        fh.flush()
        done = subprocess.run(  # noqa: S603
            ["tesseract", fh.name, "stdout", "-l", "eng", "--psm", "3", "tsv"], capture_output=True, check=False, timeout=100, env={"OMP_THREAD_LIMIT": "1", "PATH": "/usr/bin:/bin:/usr/local/bin"},  # noqa: S607
        )  # fmt: skip
    if done.returncode:
        raise ConversionError("Text recognition failed for this page")
    text, spans, sure = "", [], []
    line: tuple[str, ...] | None = None
    box = [0.0, 0.0, 0.0, 0.0]
    start = 0

    def close() -> None:
        if len(text) > start:
            spans.append([start, len(text), [round(x / scale, 1) for x in box]])

    for row in csv.DictReader(io.StringIO(done.stdout.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE):
        word = (row.get("text") or "").strip()
        if row.get("level") != "5" or not word:
            continue
        x, y, w, h = (float(row[k]) for k in ("left", "top", "width", "height"))
        here = (row["block_num"], row["par_num"], row["line_num"])
        if here != line:
            close()
            if line is not None:
                text += "\n\n" if here[:2] != line[:2] else "\n"
            line, start, box = here, len(text), [x, y, x + w, y + h]
        else:
            text += " "
            box = [min(box[0], x), min(box[1], y), max(box[2], x + w), max(box[3], y + h)]
        text += word
        sure.append(float(row["conf"]))
    close()
    quality = round(sum(sure) / len(sure), 1) if sure else 0.0
    return {"page": number, "text": text, "layout": {"kind": "scan", "width": round(width, 1), "height": round(height, 1), "quality": quality, "spans": spans}}
