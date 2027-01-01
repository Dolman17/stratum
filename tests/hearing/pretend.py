"""A pretend Dropbox and a pretend local model for the hearing walkthrough, and the parts of Stratum that talk to them.

Everything is made up. The API, worker, scheduler, database and web app are the real ones; only the two providers are simulated."""

import io
import json
import sys
import threading
import time
import uuid
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "services/api/tests"))
PORT = 9185
CASE = "/HR/Alder Mill/Stock case"


# --- The two providers ------------------------------------------------------------------------------------------------
def papers() -> dict[str, bytes]:
    from docx import Document
    from openpyxl import Workbook
    from PIL import Image, ImageDraw, ImageFont

    def save(x) -> bytes:
        out = io.BytesIO()
        x.save(out)
        return out.getvalue()

    d = Document()
    d.add_heading("Statement of J Marsh", 1)
    d.add_paragraph("I work in the yard. On 2 November 2026 I was on the late shift.")
    d.add_paragraph("I saw two pallets leave the yard at 18:40 without a delivery note. The gate was open.")
    p = Document()
    p.add_heading("Stock policy, version 3", 1)
    p.add_paragraph("Effective from 1 March 2026.")
    p.add_paragraph("4.2 Every pallet needs a signed delivery note.")
    p.add_paragraph("4.3 The gate is closed when nobody is in the yard.")
    b = Workbook()
    b.active.title = "Rota"
    for row in (("Name", "Shift", "Date"), ("J Marsh", "Late", "2 November 2026"), ("P Okoro", "Early", "2 November 2026")):
        b.active.append(row)
    img = Image.new("RGB", (1240, 900), "white")
    draw, font = ImageDraw.Draw(img), ImageFont.load_default(32)
    for n, line in enumerate(("Gate log, north yard, 2 November 2026", "18:12 van in, empty", "18:41 one pallet left with a signed delivery note", "18:45 gate closed")):
        draw.text((90, 110 + n * 80), line, fill="black", font=font)
    scan = io.BytesIO()
    img.save(scan, "PDF", resolution=150)
    return {"Statements/Statement J Marsh.docx": save(d), "Policies/Stock policy.docx": save(p), "Evidence/Gate log scan.pdf": scan.getvalue(), "Evidence/Rota.xlsx": save(b), "Evidence/Photo original.raw": b"\0\1\2 not a file that can be read"}


def rules():
    """What both pretend models find and ask."""
    from fake_reader import Reader

    reader = Reader()
    reader.types = {"Statement": "statement", "policy": "policy"}
    reader.items = [
        {"kind": "supporting", "quote": "I saw two pallets leave the yard at 18:40", "about": "Released two pallets of stock without a delivery note", "who": "J Marsh"},
        {"kind": "conflicting", "quote": "one pallet left with a signed delivery note", "about": "Released two pallets of stock without a delivery note"},
        {"kind": "policy", "quote": "Every pallet needs a signed delivery note"},
        {"kind": "allegation", "quote": "the till was short by 40 pounds", "text": "The till was short by £40"},
    ]
    reader.questions = [{"quote": "The gate was open", "question": "What can you tell me about the gate?", "follow_ups": ["Who usually closes it?"]}, {"quote": "I signed the note for one pallet", "question": "What do you say about this?"}]
    reader.conflicts = [("I saw two pallets leave the yard at 18:40", "one pallet left with a signed delivery note", "How do you explain the difference?")]
    reader.answers = [{"quote": "one pallet left with a signed delivery note", "text": "The gate log records one pallet with a signed note"}]
    reader.matches = [{"about": "What can you tell me about the gate", "status": "asked", "asked": ["1:6"], "answer": ["1:7"]}]
    return reader


def providers() -> None:
    from fake_dropbox import FakeDropbox

    box, reader, on = FakeDropbox(), rules(), {"ai": True, "seconds": 0}
    for name, data in papers().items():
        box.put(f"{CASE}/{name}", data)
    box.put("/HR/Alder Mill/Other case/Unrelated statement.txt", b"UNRELATED SECRET about somebody else.")
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a) -> None: ...

        def _send(self, code: int, data: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, body, code: int = 200) -> None:
            self._send(code, json.dumps(body).encode())

        def do_GET(self) -> None:
            if not on["ai"]:
                return self._json({"error": "stopped"}, 503)
            names = ["qwen2.5:7b", "bge-m3"]
            return self._json({"models": [{"name": n, "model": n, "size": 1} for n in names], "version": "pretend"})

        def do_POST(self) -> None:
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if self.path == "/api/chat":
                time.sleep(on["seconds"])  # A real model takes its time, and the progress can only be seen then.
            with lock:
                if self.path.startswith("/2/"):
                    reply = box(httpx.Request("POST", f"https://api.dropboxapi.com{self.path}", content=raw, headers={k: v for k, v in self.headers.items() if k.lower().startswith("dropbox")}))
                    return self._send(reply.status_code, reply.content)
                body = json.loads(raw or b"{}")
                if self.path == "/control/put":
                    box.put(f"{CASE}/{body['name']}", body["text"].encode())
                    return self._json({})
                if self.path == "/control/ai":
                    on["ai"] = body["on"]
                    return self._json({})
                if self.path == "/control/slow":
                    on["seconds"] = body["seconds"]
                    return self._json({})
                if not on["ai"]:
                    return self._json({"error": "stopped"}, 503)
                if self.path == "/api/embed":
                    return self._json({"embeddings": [[1.0] + [0.1] * 1023 for _ in body["input"]]})
                if self.path == "/api/chat":
                    return self._json({"message": {"content": json.dumps(reader(body))}, "prompt_eval_count": 10, "eval_count": 5, "done_reason": "stop"})
                return self._json({})

    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


def use_pretend_dropbox() -> None:
    from stratum.integrations import base

    def forward(r: httpx.Request) -> httpx.Response:
        if not (r.url.host or "").endswith("dropboxapi.com"):
            return httpx.Response(503)
        keep = {k: v for k, v in r.headers.items() if k.lower().startswith("dropbox")}
        got = httpx.post(f"http://127.0.0.1:{PORT}{r.url.path}", content=r.read(), headers=keep, timeout=30, trust_env=False)
        return httpx.Response(got.status_code, content=got.content)

    # Set directly: use_fixture_transport() is only for unit tests, where the server does not wake its workers.
    base._transport = httpx.MockTransport(forward)


def use_pretend_claude() -> None:
    """Answers with quotations from the text that Stratum prepared. Nothing goes to Anthropic."""
    import re

    from pydantic import SecretStr
    from stratum.ai import providers
    from stratum.config import get_settings

    get_settings().anthropic_api_key = SecretStr("pretend")

    from stratum.services.hearing_reader import MATERIAL, STAND_INS

    reader = rules()

    def call(provider, model, system, user, limit, client=None):
        if MATERIAL in user:  # Reading a document, or writing the questions.
            data = reader({"messages": [{"content": user.split(STAND_INS)[0]}, {"content": user}]})
            return {"text": json.dumps(data), "input_tokens": 1500, "output_tokens": 300, "latency_ms": 5, "refused": False, "truncated": False}
        found = [(a, t) for a, title, t in re.findall(r'<source id="(S\d+)" title="([^"]*)">\n(.*?)\n</source>', user, re.S) if not title.startswith("Context")]
        cite = [{"ref": a, "quote": t} for a, t in found]
        log = next((c for c in cite if "signed delivery note" in c["quote"] and "one pallet" in c["quote"]), cite[0])
        reply = {
            "summary": "The statement and the gate log do not agree about the number of pallets.", "draft": "", "conflicts": [{"description": "The statement says two pallets left, and the gate log says one", "citations": cite[:2]}],
            "claims": [{"text": "The gate log speaks for the person, because it records a signed note", "kind": "analysis", "citations": [log]}, {"text": "The camera at the gate may not have been checked", "kind": "analysis", "citations": []}],
            "items": [{"type": "question", "text": "How was this delivery recorded at the time?", "citations": [log]}], "gaps": ["There is no statement from the driver of the van"],
        }  # fmt: skip
        return {"text": json.dumps(reply), "input_tokens": 1200, "output_tokens": 400, "latency_ms": 5, "refused": False, "truncated": False}

    providers.call = call


# --- A signed-in chair and one case --------------------------------------------------------------------------------------
def seed(state: str) -> None:
    from sqlalchemy import select, update
    from stratum import models as m
    from stratum.ai import registry
    from stratum.context import token_hash
    from stratum.crypto import encrypt_json
    from stratum.db import new_session

    with new_session() as db:
        user = db.scalar(select(m.User).where(m.User.role == "owner"))
        db.execute(update(m.User).values(mfa_enabled=True))
        token = uuid.uuid4().hex
        db.add(m.UserSession(user_id=user.id, token_hash=token_hash(token), csrf_token=uuid.uuid4().hex, mfa_verified_at=m.now(), expires_at=m.now() + timedelta(hours=8)))
        db.add(m.IntegrationAccount(provider="dropbox", external_account="rowan@consultant.example", token=encrypt_json({"access_token": "pretend", "refresh_token": "pretend"}), token_expires_at=m.now() + timedelta(days=2), scopes=[], capabilities={"files_read": True, "files_write": False}))
        registry.seed(db)
        db.flush()
        db.execute(update(m.AiModel).where(m.AiModel.name == "qwen2.5:7b").values(licence_accepted=True, enabled=True))
        client = m.Client(name="Alder Mill Ltd", status="active", synthetic=True)
        db.add(client)
        db.commit()
    cookie = {"name": "stratum_session", "value": token, "domain": "localhost", "path": "/", "expires": -1, "httpOnly": True, "secure": False, "sameSite": "Lax"}
    Path(state).write_text(json.dumps({"cookies": [cookie], "origins": []}))


def main() -> None:
    what = sys.argv[1]
    if what == "providers":
        return providers()
    use_pretend_dropbox()
    use_pretend_claude()
    if what == "seed":
        return seed(sys.argv[2])
    if what == "api":
        import uvicorn

        return uvicorn.run("stratum.main:app", port=int(sys.argv[2]), log_level="warning")
    if what == "scheduler":
        from stratum_worker.scheduler import main as schedule

        return schedule()
    from stratum_worker.app import app

    return app.worker_main(["worker", "-Q", "interactive,gpu,ingestion,research,export,maintenance", "-c", "2", "--loglevel", "ERROR"])


if __name__ == "__main__":
    main()
