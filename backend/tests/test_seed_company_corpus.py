"""The company-full seeding profile copies the corpus to the host, then loads that copy."""

import subprocess
from functools import partial

import pytest

from app.db import seed_demo_corpus

REMOTE_DIR = "/srv/corpus/company_history_1k"


@pytest.fixture
def remote(monkeypatch):
    calls: list[list[str]] = []
    followed: list[str] = []
    status = {"load": 0}

    def runner(argv, check=False, capture_output=False):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, returncode=0, stdout=b"")

    def follow(target, *, log_path, runner, timeout_seconds):
        followed.append(log_path)
        return status["load"]

    monkeypatch.setattr(
        seed_demo_corpus, "push_corpus", partial(seed_demo_corpus.push_corpus, runner=runner)
    )
    monkeypatch.setattr(
        seed_demo_corpus,
        "load_remote_corpus",
        partial(seed_demo_corpus.load_remote_corpus, runner=runner, follow=follow),
    )
    return calls, followed, status


def _main(corpus_dir):
    (corpus_dir / "manifest.jsonl").write_text("{}\n")
    return seed_demo_corpus.main(
        [
            "--profile", "company-full", "--skip-workspace", "--corpus-dir", str(corpus_dir),
            "--ssh-host", "deploy", "--corpus-host-dir", "/srv/corpus",
            "--workspace-slug", "history", "--actor", "seeder",
        ]
    )  # fmt: skip


def test_the_company_profile_loads_the_corpus_it_copied(remote, tmp_path, capsys):
    calls, followed, _ = remote

    assert _main(tmp_path) == 0

    mkdir, copy, probe, start = calls
    assert mkdir == ["ssh", "deploy", f"mkdir -p {REMOTE_DIR}"]
    assert copy[-1] == f"deploy:{REMOTE_DIR}/"
    assert probe[:2] == start[:2] == ["ssh", "deploy"]
    assert "/corpus/company_history_1k/manifest.jsonl" in start[2]
    assert "history" in start[2] and "seeder" in start[2]
    assert followed == ["/srv/corpus/load-company_history_1k.log"]
    assert "Company-history corpus loaded into history." in capsys.readouterr().out


def test_a_failed_company_load_fails_the_command(remote, tmp_path, capsys):
    _, _, status = remote
    status["load"] = 3

    assert _main(tmp_path) == 1
    assert "The container load exited 3" in capsys.readouterr().err
