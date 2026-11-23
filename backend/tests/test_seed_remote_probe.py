"""The remote corpus load probe recognises a load already running on the host."""

import subprocess
import sys

from app.db.seed_demo_corpus import RemoteTarget, load_remote_corpus


def test_a_load_process_on_the_host_is_followed_rather_than_restarted(capsys):
    calls = []

    def ssh_to_this_machine(argv, check=False, capture_output=False):
        calls.append(list(argv))
        if len(calls) > 1:
            return subprocess.CompletedProcess(argv, returncode=1)
        assert argv[:2] == ["ssh", "host"]
        return subprocess.run(["sh", "-c", argv[2]], check=check, capture_output=capture_output)

    loader = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", "app.db.load_demo_corpus"]
    )
    try:
        load_remote_corpus(
            RemoteTarget(ssh_host="host"),
            slug="demo-lab",
            actor="seed_demo_corpus",
            remote_dir="/srv/fermplot/corpus/company_history_1k",
            runner=ssh_to_this_machine,
            follow=lambda target, **_: 0,
        )
    finally:
        loader.kill()
        loader.wait()

    assert len(calls) == 1
    assert "already running" in capsys.readouterr().out
