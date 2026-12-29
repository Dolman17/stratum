"""After a merge the checks are skipped only when exactly the same files have already passed. Any doubt means that they run."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / ".github/scripts/already-passed.sh"


@pytest.fixture
def repo(tmp_path):
    """main and a branch, each a commit ahead of nothing but the first commit, and a stand-in for gh."""

    def git(*args: str) -> str:
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args], cwd=tmp_path / "r", check=True, capture_output=True, text=True).stdout.strip()

    (tmp_path / "r").mkdir()
    (tmp_path / "bin").mkdir()
    git("init", "-q", "-b", "main")

    def commit(name: str) -> None:
        (tmp_path / "r" / name).write_text(name)
        git("add", name)
        git("commit", "-qm", name)

    def answer(body: str) -> None:
        gh = tmp_path / "bin" / "gh"
        gh.write_text(f'#!/bin/sh\necho "$@" > {tmp_path}/asked\n{body}\n')
        gh.chmod(0o755)

    def run() -> str:
        env = {**os.environ, "PATH": f"{tmp_path}/bin:{os.environ['PATH']}", "GITHUB_REPOSITORY": "someone/something"}
        done = subprocess.run(["bash", str(SCRIPT)], cwd=tmp_path / "r", env=env, capture_output=True, text=True, check=True)
        return done.stdout.strip().splitlines()[-1]

    commit("first")
    git("checkout", "-qb", "topic")
    commit("change")
    git("checkout", "-q", "main")
    answer("echo 1")
    run.git, run.commit, run.answer, run.asked = git, commit, answer, tmp_path / "asked"
    return run


def test_the_same_files_that_passed_are_not_checked_again(repo):
    repo.git("merge", "-q", "--no-ff", "topic")
    assert repo() == "passed=true"
    assert repo.git("rev-parse", "topic") in repo.asked.read_text()


def test_a_branch_that_was_behind_main_is_checked_again(repo):
    repo.commit("meanwhile")
    repo.git("merge", "-q", "--no-ff", "topic")
    assert repo() == "passed=false"


def test_a_direct_push_is_checked(repo):
    repo.commit("direct")
    assert repo() == "passed=false"


@pytest.mark.parametrize("body", ["echo 0", "exit 1", "echo", "echo '{\"message\": \"Not Found\"}'"])
def test_checks_run_when_the_branch_did_not_pass_or_github_cannot_say(repo, body):
    repo.git("merge", "-q", "--no-ff", "topic")
    repo.answer(body)
    assert repo() == "passed=false"
