"""Writes docs/DEPENDENCIES.md from the installed Python packages, package-lock.json and Cargo.lock.

uv run --with pip-licenses python infra/licences.py
"""

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOTES = {
    "pymupdf": "AGPL-3.0 or a commercial licence from Artifex. Suitable while you alone use Stratum on your own server. **Decide before giving Stratum, or access to it, to anyone else**: publish the source to them, buy a licence, or replace it",
    "docxtpl": "LGPL-2.1. Used unchanged as a library",
    "psycopg": "LGPL-3.0. Used unchanged as a library",
    "psycopg-binary": "LGPL-3.0. Used unchanged as a library",
    "certifi": "MPL-2.0. Used unchanged",
    "pathspec": "MPL-2.0. Development only",
    "tqdm": "MPL-2.0 and MIT. Used unchanged",
}


def short(text: str) -> str:
    return "Apache-2.0" if len(text) > 120 else text.replace("|", "/").replace("\n", " ")


def main() -> None:
    python = json.loads(subprocess.run([str(Path(sys.executable).parent / "pip-licenses"), "--format=json"], capture_output=True, text=True, check=True).stdout)  # noqa: S603
    python = [p for p in python if not p["Name"].startswith("stratum")]
    lock = json.loads((ROOT / "package-lock.json").read_text())["packages"]
    web = [(k.split("node_modules/")[-1], v["version"], v.get("license", "?")) for k, v in lock.items() if "node_modules/" in k and not v.get("dev") and not v.get("link")]
    meta = json.loads(subprocess.run(["cargo", "metadata", "--format-version", "1", "--locked", "--filter-platform", "x86_64-pc-windows-msvc"], cwd=ROOT / "apps/desktop", capture_output=True, text=True, check=True).stdout)  # noqa: S603, S607
    rust = [(p["name"], p["version"], p["license"] or "?") for p in meta["packages"] if p["source"]]
    out = [
        "# Dependencies and licences",
        "Made by `infra/licences.py` from the locked versions. Not legal advice.",
        "",
        "## Read these first",
        "| Package | Position |",
        "|---|---|",
        *(f"| {p['Name']} {p['Version']} | {NOTES[p['Name'].lower()]} |" for p in python if p["Name"].lower() in NOTES),
        "| LibreOffice, FFmpeg, Tesseract, ClamAV, PostgreSQL, Redis 7, Caddy, Ollama | Separate programs in their own containers or processes. Redis 7.4 and later is RSALv2 or SSPL, which allows this use |",
        "| Language and speech models | Each has its own terms, shown in Settings, AI, where you accept them. The 3B Qwen 2.5 models are for non-commercial use, so do not use them for paid work |",
        "",
        "## Accepted security findings",
        "| Finding | Why it is accepted | Check again |",
        "|---|---|---|",
        "| Pillow 13.0.0, CVE-2026-137940 | No fixed version exists. It affects `ImageMath`, which Stratum never calls. Pillow is here only because ReportLab needs it, and Stratum passes it no uploaded images | At each upgrade: `pip-audit` |",
        "",
        "## Totals",
        f"{len(python)} Python packages including development tools, {len(web)} packages in the web screens, {len(rust)} Rust crates in the Windows app.",
    ]
    for title, rows in (("Python", [(p["Name"], p["Version"], short(p["License"])) for p in python]), ("Web screens", web), ("Windows app", rust)):
        counts = Counter(r[2] for r in rows)
        out += ["", f"## {title}", "| Licence | Packages |", "|---|---|"]
        out += [f"| {name} | {', '.join(sorted({f'{n} {v}' for n, v, x in rows if x == name}, key=str.lower))} |" for name, _ in counts.most_common()]
    (ROOT / "docs/DEPENDENCIES.md").write_text("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
