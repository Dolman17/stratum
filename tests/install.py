"""Checks a Compose installation from the outside: `python tests/install.py <folder>`.

The folder is a fresh clone where `infra/stratum.sh setup` and `up` have run with its own STRATUM_PROJECT and STRATUM_PORT.
Use a throwaway project: this creates an owner and a synthetic client. It removes only the second project that it makes itself.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pyotp

FOLDER = Path(sys.argv[1]).resolve()
PASSWORD = "a long install passphrase"
EMAIL = "owner@install.example"


def settings(folder: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in (folder / ".env").read_text().splitlines() if "=" in line and not line.startswith("#"))


def run(folder: Path, *command: str, text: str | None = None, ok: bool = True) -> str:
    done = subprocess.run(command, cwd=folder, input=text, capture_output=True, text=True, timeout=300)
    if ok and done.returncode:
        raise SystemExit(f"{' '.join(command)}\n{done.stdout[-1500:]}\n{done.stderr[-1500:]}")
    return done.stdout


def compose(folder: Path, *command: str, **options) -> str:
    return run(folder, "docker", "compose", *command, **options)


class Browser:
    """A signed-in session as Tailscale Serve would deliver it."""

    def __init__(self, folder: Path):
        s = settings(folder)
        self.http = httpx.Client(base_url=f"http://127.0.0.1:{s['STRATUM_PORT']}", timeout=30, headers={"Origin": s["STRATUM_PUBLIC_URL"], "X-Forwarded-Proto": "https"})
        self.cookies: dict[str, str] = {}
        self.csrf = ""

    def call(self, method: str, path: str, **options):
        headers = {"X-CSRF-Token": self.csrf, "Idempotency-Key": uuid.uuid4().hex, "Cookie": "; ".join(f"{k}={v}" for k, v in self.cookies.items()), **options.pop("headers", {})}
        reply = self.http.request(method, f"/api/v1{path}", headers=headers, **options)
        for item in reply.headers.get_list("set-cookie"):  # Secure cookies: kept by hand, because this test speaks to the port behind HTTPS.
            name, value = item.split(";")[0].split("=", 1)
            assert "secure" in item.lower() and "httponly" in item.lower(), item
            self.cookies[name] = value
        if reply.status_code >= 400:
            raise SystemExit(f"{method} {path}: {reply.status_code} {reply.text[:400]}")
        return reply.json() if reply.content and "json" in reply.headers.get("content-type", "") else reply

    def sign_in(self, secret: str | None = None) -> str:
        self.call("POST", "/auth/login", json={"email": EMAIL, "password": PASSWORD, **({"code": pyotp.TOTP(secret).now()} if secret else {})})
        self.csrf = self.call("GET", "/auth/me")["csrf_token"]
        if secret is None:
            secret = self.call("POST", "/auth/mfa/enrol")["secret"]
            self.call("POST", "/auth/mfa/verify", json={"code": pyotp.TOTP(secret).now()})
            self.csrf = self.call("GET", "/auth/me")["csrf_token"]
        return secret


def until(what: str, test, seconds: int = 60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if found := test():
                return found
        except (httpx.HTTPError, SystemExit):
            pass
        time.sleep(0.5)
    raise SystemExit(f"timed out: {what}")


def ready(folder: Path) -> None:
    until("health", lambda: Browser(folder).call("GET", "/health/ready")["status"] == "ok", 90)


def passed(text: str) -> None:
    print(f"ok  {text}", flush=True)


def main() -> None:
    env = settings(FOLDER)
    ready(FOLDER)
    page = httpx.get(f"http://127.0.0.1:{env['STRATUM_PORT']}/matters/anything")
    assert page.status_code == 200 and 'id="root"' in page.text and "script-src 'self'" in page.headers["content-security-policy"]
    assert httpx.get(f"http://127.0.0.1:{env['STRATUM_PORT']}/assets/missing.js").status_code == 404
    passed("web pages are served with a content security policy")

    boxes = json.loads(run(FOLDER, "docker", "inspect", *compose(FOLDER, "ps", "-q").split()))
    for box in boxes:
        name = box["Config"]["Labels"]["com.docker.compose.service"]
        ports = [p for p in box["NetworkSettings"]["Ports"].values() if p]
        assert not ports if name != "web" else all(b["HostIp"] == "127.0.0.1" for p in ports for b in p), (name, ports)
        assert "ALL" in box["HostConfig"]["CapDrop"] and not box["HostConfig"]["Privileged"]
        if name in ("api", "worker", "worker-gpu", "scheduler", "converter", "web", "redis"):
            assert box["Config"]["User"].split(":")[0] not in ("", "0") and box["HostConfig"]["ReadonlyRootfs"], name
        shown = json.dumps(box["Config"]["Env"])
        for file in ("master_key", "database_password", "database_admin_password"):
            assert (FOLDER / "infra/secrets" / file).read_text().strip() not in shown, f"{name} shows a secret"
    passed("only the web port is open, on 127.0.0.1; services are not root; secrets are not in settings")
    out = compose(FOLDER, "exec", "-T", "converter", "python3.12", "-c", "import socket\nfor h in ('db', '1.1.1.1'):\n  try: socket.create_connection((h, 5432 if h == 'db' else 443), 3); print('reached', h)\n  except OSError: print('blocked', h)")
    assert out.split() == ["blocked", "db", "blocked", "1.1.1.1"], out
    passed("the converter reaches neither the database nor the internet")

    compose(FOLDER, "exec", "-T", "api", "stratum", "create-owner", "--email", EMAIL, "--name", "Install Check", "--password-stdin", text=PASSWORD + "\n")
    browser = Browser(FOLDER)
    secret = browser.sign_in()
    passed("owner created, signed in, two-step sign-in turned on")
    client = browser.call("POST", "/clients", json={"name": "Synthetic Bakery"})
    word = (Path(__file__).parent / "fixtures" / "policy.docx").read_bytes()
    source = browser.call("POST", "/sources", files={"file": ("policy.docx", word, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}, data={"client_id": client["id"]})
    version = source["version"]["id"]
    until("search finds the uploaded file", lambda: "aubergine" in json.dumps(browser.call("GET", "/sources/search", params={"q": "aubergine clause", "client_id": client["id"]})), 60)
    passed("a Word file went through the worker and the converter into search")
    browser.call("PUT", "/integrations/dropbox/setup", json={"client_id": "synthetic-app", "client_secret": "synthetic-app-secret"})
    dump = compose(FOLDER, "exec", "-T", "db", "psql", "-U", "postgres", "-d", "stratum", "-Atc", "select value from settings where key like 'connection:%'")
    assert "synthetic-app" in dump and "synthetic-app-secret" not in dump
    for service, may in (("worker", "yes"), ("api", "no"), ("worker-gpu", "no")):
        found = compose(FOLDER, "exec", "-T", service, "sh", "-c", "touch /var/lib/whisper/.t 2>/dev/null && rm /var/lib/whisper/.t && echo yes || echo no").strip()
        assert found == may, f"{service} can write speech models: {found}"
    passed("an integration set up in the app is stored encrypted; only one worker can add speech models")

    def health() -> dict:
        return browser.call("GET", "/ops/status")["health"]

    def working() -> bool:
        states = {x["name"]: x["state"] for x in health()["services"]}
        return all(states[x] == "ready" for x in ("api_live", "api_ready", "database", "redis", "worker", "worker_gpu", "scheduler", "converter", "storage"))

    until("every process and service reports to System health", working, 120)
    assert not health()["missing"] and {p["service"] for p in health()["pools"]} == {"api", "worker", "worker-gpu", "scheduler"}
    box = compose(FOLDER, "ps", "-q", "api").strip()
    before = run(FOLDER, "docker", "inspect", "-f", "{{.State.StartedAt}}", box)
    compose(FOLDER, "stop", "db")
    try:
        cookie = {"Cookie": "; ".join(f"{k}={v}" for k, v in browser.cookies.items())}
        assert browser.http.get("/api/v1/clients", headers=cookie).status_code == 503
        assert browser.http.get("/api/v1/health/live").status_code == 200
        shown = compose(FOLDER, "exec", "-T", "api", "stratum", "health")
        assert "api (" in shown and "scheduler" in shown, shown
    finally:
        compose(FOLDER, "start", "db")
    ready(FOLDER)
    browser.call("GET", "/clients")
    assert run(FOLDER, "docker", "inspect", "-f", "{{.State.StartedAt}}", box) == before
    until("everything is back after PostgreSQL returned", working, 150)
    passed("System health covers every process; PostgreSQL stopped and started, and the API recovered without a restart")

    compose(FOLDER, "restart")
    ready(FOLDER)
    again = Browser(FOLDER)
    time.sleep(31 - time.time() % 30)  # Each code works once.
    again.sign_in(secret)
    assert client["id"] in json.dumps(again.call("GET", "/clients"))
    assert "client_id=synthetic-app" in again.call("POST", "/integrations/dropbox/connect", json={})["url"]
    passed("everything is still there after a restart")

    # As the Windows app does it: ask, wait, download in parts through the web server, and compare with the recorded hash.
    job = again.call("POST", "/ops/backups/copies")["job_id"]
    until("the server makes a backup", lambda: again.call("GET", f"/ops/backups/copies/{job}")["status"] == "succeeded", 120)
    made = again.call("GET", f"/ops/backups/copies/{job}")["backup"]
    part = 1 << 20
    copy = b"".join(again.call("GET", f"/ops/backups/{made['id']}/archive", headers={"Range": f"bytes={n}-{min(n + part, made['size']) - 1}"}).content for n in range(0, made["size"], part))
    assert hashlib.sha256(copy).hexdigest() == made["sha256"]
    passed("a backup downloaded in parts through the web server matches its recorded hash")
    second = FOLDER.parent / f"{FOLDER.name}-restored"
    shutil.rmtree(second, ignore_errors=True)
    shutil.copytree(FOLDER, second, ignore=shutil.ignore_patterns("node_modules", ".venv", "target"))
    for old in (second / "backups").glob("stratum-*.tar"):
        old.unlink()
    (second / "backups" / made["filename"]).write_bytes(copy)  # Only the downloaded file is restored.
    if os.geteuid() == 0:  # As in setup: the folders belong to the user inside the containers.
        for path in (second / "backups", *(second / "backups").iterdir()):
            os.chown(path, int(env["STRATUM_UID"]), int(env["STRATUM_GID"]))
    text = (second / ".env").read_text()
    text = re.sub(r"^STRATUM_PROJECT=.*$", f"STRATUM_PROJECT={env['STRATUM_PROJECT']}-restored", text, flags=re.M)
    text = re.sub(r"^STRATUM_PORT=.*$", f"STRATUM_PORT={int(env['STRATUM_PORT']) + 1}", text, flags=re.M)
    (second / ".env").write_text(text)
    try:
        report = run(second, "infra/stratum.sh", "restore", f"backups/{made['filename']}")
        restored = Browser(second)
        time.sleep(31 - time.time() % 30)
        restored.sign_in(secret)
        body = restored.http.get(f"/api/v1/source-versions/{version}/content", headers={"Cookie": "; ".join(f"{k}={v}" for k, v in restored.cookies.items())})
        assert body.content == word and '"valid": true' in report
        passed("the downloaded backup restored into a second, empty project: same file, valid audit chain")
        refused = subprocess.run(["infra/stratum.sh", "restore", f"backups/{made['filename']}"], cwd=second, capture_output=True, text=True)
        assert refused.returncode and "never overwritten" in refused.stderr
        passed("restoring over existing data is refused")

        secrets = second / "infra/secrets"
        old = (secrets / "master_key").read_text().strip()
        new = compose(second, "exec", "-T", "api", "stratum", "generate-key").strip()
        (secrets / "retired_keys").write_text(f"k1:{old}")
        (secrets / "master_key").write_text(new)
        with (second / ".env").open("a") as file:
            file.write("\nSTRATUM_MASTER_KEY_ID=k2\n")
        compose(second, "up", "-d", "--no-build", "--force-recreate")
        ready(second)
        assert '"valid": true' in run(second, "infra/stratum.sh", "verify")
        after = Browser(second)
        time.sleep(31 - time.time() % 30)
        after.sign_in(secret)
        passed("after the documented key change, old files and two-step sign-in still work")
    finally:
        if not os.environ.get("KEEP"):
            compose(second, "down", "-v", "--remove-orphans")
            shutil.rmtree(second)


if __name__ == "__main__":
    main()
