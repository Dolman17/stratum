"""`infra/stratum.sh gpu on` must leave COMPOSE_FILE alone, because a server may add its own storage file there, and must undo itself."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
ENV = "COMPOSE_PROFILES=ollama\nCOMPOSE_FILE=compose.yml:compose.override.yml\nSTRATUM_PORT=1\nSTRATUM_VERSION=abc\n"


@pytest.fixture
def server(tmp_path):
    """A copy of the script with stand-ins for docker, curl and sleep."""
    (tmp_path / "infra").mkdir()
    (tmp_path / "bin").mkdir()
    shutil.copy(ROOT / "infra/stratum.sh", tmp_path / "infra/stratum.sh")
    (tmp_path / ".env").write_text(ENV)

    def command(name: str, body: str) -> None:
        path = tmp_path / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def run(*args: str, runtimes: str = '{"nvidia":{},"runc":{}}', card: bool = True, build: bool = True, old_card_image: bool = True) -> tuple[int, str]:
        command("docker", f"""echo "$* [$(sed -n s/^STRATUM_GPU=//p .env)]" >> {tmp_path}/calls
case "$*" in
  "info -f"*) echo '{runtimes}' ;;
  "image inspect stratum-transcribe-cuda:old"*) {"exit 0" if old_card_image else "exit 1"} ;;
  *" build"*) {"exit 0" if build else "exit 1"} ;;
  *"exec -T worker-gpu nvidia-smi"*) {"echo GeForce GTX 1650" if card else "exit 1"} ;;
esac""")
        command("curl", "exit 0")
        command("sleep", "exit 0")
        done = subprocess.run(["bash", "infra/stratum.sh", *args], cwd=tmp_path, env={**os.environ, "PATH": f"{tmp_path}/bin:{os.environ['PATH']}"}, capture_output=True, text=True)
        return done.returncode, done.stdout + done.stderr

    run.root = tmp_path
    run.env = lambda: dict(line.split("=", 1) for line in (tmp_path / ".env").read_text().splitlines())
    run.calls = lambda: (tmp_path / "calls").read_text()
    return run


def test_on_and_off_change_one_setting(server):
    code, out = server("gpu", "on")
    assert code == 0 and "GeForce GTX 1650" in out
    assert server.env() == {**dict(x.split("=", 1) for x in ENV.splitlines()), "STRATUM_GPU": "true"}
    code, _ = server("gpu", "off")
    assert code == 0 and server.env()["STRATUM_GPU"] == "" and server.env()["COMPOSE_FILE"] == "compose.yml:compose.override.yml"


@pytest.mark.parametrize("problem", [{"card": False}, {"build": False}])
def test_a_card_that_does_not_work_is_switched_off_again(server, problem):
    code, out = server("gpu", "on", **problem)
    assert code != 0 and "without the card" in out
    assert server.env()["STRATUM_GPU"] == ""
    last = [x for x in server.calls().splitlines() if " up " in x][-1]
    assert last.endswith("[]")


def test_nothing_changes_without_the_container_toolkit(server):
    code, out = server("gpu", "on", runtimes='{"runc":{}}')
    assert code != 0 and "NVIDIA Container Toolkit" in out
    assert "STRATUM_GPU" not in server.env() and " up " not in server.calls()


def test_an_unknown_word_changes_nothing(server):
    assert server("gpu", "maybe")[0] != 0 and "STRATUM_GPU" not in server.env()


@pytest.mark.skipif(not shutil.which("docker"), reason="needs Docker Compose")
@pytest.mark.parametrize("on", [True, False])
def test_the_setting_reaches_only_the_two_services_that_need_the_card(tmp_path, on):
    shutil.copy(ROOT / "compose.yml", tmp_path)
    (tmp_path / ".env").write_text("COMPOSE_PROFILES=ollama\nSTRATUM_VERSION=abc\n" + ("STRATUM_GPU=true\n" if on else "STRATUM_GPU=\n"))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("STRATUM_", "COMPOSE_"))}
    services = json.loads(subprocess.run(["docker", "compose", "config", "--format", "json"], cwd=tmp_path, env=env, check=True, capture_output=True, text=True).stdout)["services"]
    assert {n for n, s in services.items() if s.get("runtime") == "nvidia"} == ({"worker-gpu", "ollama"} if on else set())
    worker = services["worker-gpu"]
    name = "transcribe-cuda" if on else "transcribe"
    assert worker["image"] == f"stratum-{name}:abc" and worker["build"]["target"] == name
    assert worker["environment"]["STRATUM_GPU_ENABLED"] == ("true" if on else "false")
    assert "STRATUM_GPU_ENABLED" not in services["api"]["environment"]


@pytest.mark.parametrize(("has_card_image", "stays"), [(True, "true"), (False, "")])
def test_going_back_to_a_version_from_before_the_card(server, has_card_image, stays):
    server("gpu", "on")
    env = Path(server.root / ".env")
    env.write_text(env.read_text() + "STRATUM_PREVIOUS_VERSION=old\n")
    code, _ = server("rollback", old_card_image=has_card_image)
    assert code == 0 and server.env()["STRATUM_GPU"] == stays and server.env()["STRATUM_VERSION"] == "old"
