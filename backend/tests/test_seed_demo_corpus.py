"""Tests for the demo-corpus uploader that runs on the operator's machine."""

import json
import shlex
import subprocess
from pathlib import Path

import pytest

from app.db.seed_demo_corpus import (
    COMPANY_FULL_PROFILE,
    CORPUS_FILES,
    DEMO_WORKSPACE_SLUG,
    DemoCorpusError,
    DemoSeedApi,
    RemoteTarget,
    Response,
    FULL_CORPUS_NAME,
    QA_PROFILE,
    STATUS_MARKER,
    _parse_args,
    _split_poll_output,
    corpus_copy_command,
    corpus_paths,
    default_sample_data_root,
    encode_multipart,
    ensure_local_corpus,
    ensure_remote_workspace,
    follow_remote_load,
    load_remote_corpus,
    main,
    push_corpus,
    remote_load_start_command,
    remote_workspace_command,
    retry_after_seconds,
    seed_uploads,
    select_workspace,
)

WORKSPACE_ID = "7f0f6f1a-6e9c-4d3f-8a6f-2f5a5f6b1c22"


def _json_response(status, payload, headers=None):
    return Response(status, headers or {}, json.dumps(payload).encode("utf-8"))


class FakeTransport:
    """Answers each request from a scripted queue, recording what was sent."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.sent = []

    def send(self, method, url, *, headers, body):
        self.sent.append({"method": method, "url": url, "headers": dict(headers), "body": body})
        if not self._responses:
            raise AssertionError(f"Unscripted request: {method} {url}")
        return self._responses.pop(0)


def _api(responses):
    transport = FakeTransport(responses)
    return DemoSeedApi("https://beta.example.com/", transport), transport


def _corpus(tmp_path, names=("run_1001_clean.csv", "run_1002_do_probe_spike.csv")):
    paths = []
    for name in names:
        path = tmp_path / name
        path.write_text("Time (h),OD 600\n0.0,0.7\n")
        paths.append(path)
    return paths


def test_the_shipped_corpus_files_all_exist():
    """Should name ten real files, so a typo fails here and not in front of the operator."""
    paths = corpus_paths(default_sample_data_root())

    assert len(paths) == len(CORPUS_FILES) == 10
    assert all(path.is_file() for path in paths)


def test_missing_corpus_files_are_reported_together():
    """Should name every missing file at once rather than one per run."""
    with pytest.raises(DemoCorpusError, match="Missing corpus files"):
        corpus_paths(Path("/nonexistent/sample-data/v2"))


def test_multipart_body_carries_the_filename_the_run_is_named_after():
    """Should send the file part the upload endpoint parses, with a matching boundary."""
    content_type, body = encode_multipart("run_1001_clean.csv", b"a,b\n1,2\n")

    boundary = content_type.split("boundary=")[1]
    assert body.startswith(f"--{boundary}\r\n".encode())
    assert body.endswith(f"\r\n--{boundary}--\r\n".encode())
    assert b'name="file"; filename="run_1001_clean.csv"' in body
    assert b"a,b\n1,2\n" in body


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Retry-After": "30"}, 30.0),
        ({"retry-after": "12"}, 12.0),
        ({}, 60.0),
        ({"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, 60.0),
        ({"Retry-After": "0"}, 60.0),
    ],
)
def test_retry_after_reads_only_a_positive_delta(headers, expected):
    """Should fall back to a full window rather than misread a date as a short wait."""
    assert retry_after_seconds(Response(429, headers, b"")) == expected


def test_login_sends_no_origin_and_returns_the_workspaces():
    """Should stay an API client, which is what the CSRF check on auth routes allows."""
    api, transport = _api([_json_response(200, {"workspaces": [{"id": WORKSPACE_ID, "slug": "x"}]})])

    workspaces = api.login("operator@example.com", "hunter2")

    sent = transport.sent[0]
    assert sent["url"] == "https://beta.example.com/api/auth/login"
    assert "Origin" not in sent["headers"] and "Referer" not in sent["headers"]
    assert workspaces == [{"id": WORKSPACE_ID, "slug": "x"}]


def test_a_refused_sign_in_never_echoes_the_password():
    """Should report the failure without putting the credential in the message."""
    api, _ = _api([_json_response(401, {"detail": {"code": "invalid_credentials"}})])

    with pytest.raises(DemoCorpusError) as excinfo:
        api.login("operator@example.com", "hunter2")

    assert "hunter2" not in str(excinfo.value)
    assert "401" in str(excinfo.value)


def test_selecting_the_demo_workspace_by_slug():
    """Should pick the demo workspace out of an account that also has the default one."""
    workspaces = [
        {"id": "other", "slug": "default"},
        {"id": WORKSPACE_ID, "slug": DEMO_WORKSPACE_SLUG},
    ]

    assert select_workspace(workspaces, DEMO_WORKSPACE_SLUG) == WORKSPACE_ID


def test_a_missing_demo_workspace_names_what_is_reachable():
    """Should point at the container-side step instead of uploading into the wrong workspace."""
    with pytest.raises(DemoCorpusError, match="default"):
        select_workspace([{"id": "other", "slug": "default"}], DEMO_WORKSPACE_SLUG)


def test_every_upload_carries_the_workspace_header(tmp_path):
    """Should select the workspace explicitly, never relying on a single-workspace default."""
    paths = _corpus(tmp_path)
    api, transport = _api(
        [
            _json_response(200, {"runs": []}),
            _json_response(201, {"run_id": "r1", "is_duplicate": False}),
            _json_response(201, {"run_id": "r2", "is_duplicate": False}),
        ]
    )

    outcomes = seed_uploads(api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0)

    assert [outcome.state for outcome in outcomes] == ["uploaded", "uploaded"]
    assert all(sent["headers"]["X-Workspace-ID"] == WORKSPACE_ID for sent in transport.sent)


def test_files_already_seeded_are_skipped(tmp_path):
    """Should re-run without uploading a file whose run is already in the workspace."""
    paths = _corpus(tmp_path)
    api, transport = _api(
        [
            _json_response(200, {"runs": [{"name": "run_1001_clean"}]}),
            _json_response(201, {"run_id": "r2", "is_duplicate": False}),
        ]
    )

    outcomes = seed_uploads(api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0)

    assert [outcome.state for outcome in outcomes] == ["present", "uploaded"]
    assert len(transport.sent) == 2


def test_a_duplicate_short_circuit_counts_as_success(tmp_path):
    """Should treat the endpoint's 200 with is_duplicate as the file being seeded."""
    paths = _corpus(tmp_path, names=("run_1001_clean.csv",))
    api, _ = _api(
        [
            _json_response(200, {"runs": []}),
            _json_response(200, {"run_id": "r1", "file_id": None, "is_duplicate": True}),
        ]
    )

    outcomes = seed_uploads(api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0)

    assert outcomes[0].state == "duplicate"
    assert outcomes[0].ok is True


def test_a_rate_limited_upload_waits_the_advertised_interval_and_retries(tmp_path):
    """Should sleep for Retry-After rather than abandoning the corpus at the upload budget."""
    paths = _corpus(tmp_path, names=("run_1001_clean.csv",))
    api, _ = _api(
        [
            _json_response(200, {"runs": []}),
            Response(429, {"Retry-After": "7"}, b'{"detail":"rate limit exceeded"}'),
            _json_response(201, {"run_id": "r1", "is_duplicate": False}),
        ]
    )
    slept = []

    outcomes = seed_uploads(api, WORKSPACE_ID, paths, sleep=slept.append, pace_seconds=0)

    assert slept == [7.0]
    assert outcomes[0].state == "uploaded"


def test_uploads_are_paced_between_files(tmp_path):
    """Should space uploads out so the default 5/minute budget is not spent immediately."""
    paths = _corpus(tmp_path)
    api, _ = _api(
        [
            _json_response(200, {"runs": []}),
            _json_response(201, {"run_id": "r1", "is_duplicate": False}),
            _json_response(201, {"run_id": "r2", "is_duplicate": False}),
        ]
    )
    slept = []

    seed_uploads(api, WORKSPACE_ID, paths, sleep=slept.append, pace_seconds=13)

    assert slept == [13]


def test_a_rejected_upload_is_a_failure(tmp_path):
    """Should mark a non-duplicate failure so the command can exit non-zero."""
    paths = _corpus(tmp_path, names=("run_1001_clean.csv",))
    api, _ = _api(
        [
            _json_response(200, {"runs": []}),
            _json_response(400, {"detail": "Failed to process CSV"}),
        ]
    )

    outcomes = seed_uploads(api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0)

    assert outcomes[0].ok is False
    assert "400" in outcomes[0].detail


def test_the_remote_command_quotes_operator_supplied_values():
    """Should not let an address or a deploy path break out of the remote shell word."""
    target = RemoteTarget(ssh_host="host", deploy_dir="/srv/deploy dir", compose="docker compose")

    hostile = "op'; rm -rf /;'@example.com"

    argv = remote_workspace_command(hostile, DEMO_WORKSPACE_SLUG, target)

    assert argv[:2] == ["ssh", "host"]
    assert f"cd {shlex.quote('/srv/deploy dir')} && docker compose exec -T backend" in argv[2]
    assert f"--email {shlex.quote(hostile)}" in argv[2]
    assert "python -m app.db.ensure_demo_workspace" in argv[2]


def test_a_failed_remote_step_stops_before_any_upload():
    """Should refuse to upload into whatever workspace the account happens to have."""
    def runner(argv, check):
        return subprocess.CompletedProcess(argv, returncode=3)

    with pytest.raises(DemoCorpusError, match="exited 3"):
        ensure_remote_workspace("op@example.com", DEMO_WORKSPACE_SLUG, RemoteTarget(), runner=runner)


# --- company-full profile ---------------------------------------------------


class _Runner:
    """Answers each ssh/rsync invocation from a scripted queue, recording argv."""

    def __init__(self, results=None):
        self.calls = []
        self._results = list(results or [])

    def __call__(self, argv, check=False, capture_output=False):
        self.calls.append(list(argv))
        if self._results:
            returncode, stdout = self._results.pop(0)
        else:
            returncode, stdout = 0, b""
        return subprocess.CompletedProcess(argv, returncode=returncode, stdout=stdout)


def test_the_qa_profile_is_the_default_and_company_full_is_opt_in():
    assert _parse_args([]).profile == QA_PROFILE
    assert _parse_args(["--profile", "company-full"]).profile == COMPANY_FULL_PROFILE
    assert _parse_args([]).corpus_dir.name == FULL_CORPUS_NAME


def test_an_already_generated_corpus_is_not_regenerated(tmp_path, capsys):
    (tmp_path / "manifest.jsonl").write_text("{}\n")
    assert ensure_local_corpus(tmp_path) == tmp_path / "manifest.jsonl"
    assert "already generated" in capsys.readouterr().out


def test_rsync_is_preferred_and_scp_is_the_fallback(tmp_path, monkeypatch):
    target = RemoteTarget(ssh_host="host")
    present = tmp_path / "rsync"
    present.write_text("")
    argv = corpus_copy_command(tmp_path, target, "/srv/fermplot/corpus/c", rsync=present)
    assert argv[0] == str(present)
    assert argv[-2:] == [f"{tmp_path}/", "host:/srv/fermplot/corpus/c/"]

    monkeypatch.setattr("app.db.seed_demo_corpus.shutil.which", lambda name: None)
    fallback = corpus_copy_command(tmp_path, target, "/srv/x", rsync=tmp_path / "absent")
    assert fallback[0] == "scp"


def test_the_remote_directory_is_created_before_the_copy(tmp_path):
    runner = _Runner()
    remote = push_corpus(tmp_path, RemoteTarget(ssh_host="host"), runner=runner)
    assert remote == "/srv/fermplot/corpus/company_history_1k"
    assert runner.calls[0][:2] == ["ssh", "host"]
    assert "mkdir -p" in runner.calls[0][2]
    assert runner.calls[1][-1].endswith("company_history_1k/")


def test_a_root_owned_corpus_directory_points_at_the_runbook(tmp_path):
    runner = _Runner([(1, b"")])
    with pytest.raises(DemoCorpusError, match="root-owned"):
        push_corpus(tmp_path, RemoteTarget(ssh_host="host"), runner=runner)


def test_a_failed_copy_stops_before_the_load(tmp_path):
    runner = _Runner([(0, b""), (12, b"")])
    with pytest.raises(DemoCorpusError, match="exited 12"):
        push_corpus(tmp_path, RemoteTarget(ssh_host="host"), runner=runner)


def test_the_load_is_detached_so_the_ssh_session_can_end():
    argv = remote_load_start_command(
        RemoteTarget(ssh_host="host", deploy_dir="/srv/deploy dir", compose="docker compose"),
        slug="demo-lab",
        actor="seed_demo_corpus",
        manifest="/corpus/company_history_1k/manifest.jsonl",
        log_path="/srv/fermplot/corpus/load.log",
    )
    remote = argv[2]
    assert argv[:2] == ["ssh", "host"]
    assert f"cd {shlex.quote('/srv/deploy dir')} &&" in remote
    assert "setsid nohup sh -c" in remote
    # The braces are what make `&&` bind to the whole chain rather than
    # backgrounding the `cd` with it.
    assert "} && echo started" in remote
    assert "python -m app.db.load_demo_corpus" in remote
    assert "echo $? > /srv/fermplot/corpus/load.log.status" in remote


def test_the_load_command_survives_both_shells_it_crosses():
    """Should reach the container intact: ssh runs a shell, and so does `sh -c`."""
    hostile = "demo'; rm -rf /;'lab"
    remote = remote_load_start_command(
        RemoteTarget(),
        slug=hostile,
        actor="an operator",
        manifest="/corpus/c/manifest.jsonl",
        log_path="/srv/log",
    )[2]

    # Peel the outer shell: the argument to `sh -c` is one word to it.
    tail = remote[remote.index("sh -c ") + len("sh -c ") :]
    inner = shlex.split(tail)[0]
    # Peel the inner shell: the slug and the actor are one word each to it.
    words = shlex.split(inner)

    assert words[words.index("--workspace") + 1] == hostile
    # The actor is the last argument, so shlex leaves the `;` that starts the
    # status-recording command attached to it.
    assert words[words.index("--actor") + 1].removesuffix(";") == "an operator"


def test_poll_output_splits_new_lines_from_the_exit_status():
    lines, status = _split_poll_output("one\ntwo\n")
    assert (lines, status) == (["one", "two"], None)
    lines, status = _split_poll_output(f"one\n{STATUS_MARKER}0\n")
    assert (lines, status) == (["one"], 0)
    lines, status = _split_poll_output(f"{STATUS_MARKER}nonsense\n")
    assert (lines, status) == ([], 1)


def test_following_prints_each_line_once_and_returns_the_exit_status(capsys):
    runner = _Runner(
        [
            (0, b"first\nsecond\n"),
            (0, b"third\n"),
            (0, f"fourth\n{STATUS_MARKER}0\n".encode()),
        ]
    )
    status = follow_remote_load(
        RemoteTarget(),
        log_path="/srv/log",
        runner=runner,
        sleep=lambda _: None,
        clock=lambda: 0.0,
    )
    assert status == 0
    assert capsys.readouterr().out.splitlines() == ["first", "second", "third", "fourth"]
    # Each poll asks only for what it has not already printed.
    assert [call[2].split()[2] for call in runner.calls] == ["+1", "+3", "+4"]


def test_following_times_out_without_stopping_the_load():
    clock = iter([0.0, 0.0, 100.0, 100.0])
    runner = _Runner([(0, b"working\n"), (0, b"still working\n")])
    with pytest.raises(DemoCorpusError, match="still running"):
        follow_remote_load(
            RemoteTarget(ssh_host="host"),
            log_path="/srv/log",
            runner=runner,
            sleep=lambda _: None,
            clock=lambda: next(clock),
            timeout_seconds=10,
        )


def test_a_load_already_running_is_followed_rather_than_restarted(capsys):
    runner = _Runner([(0, b"running\n")])
    followed = {}

    def follow(target, *, log_path, runner, timeout_seconds):
        followed["log_path"] = log_path
        return 0

    load_remote_corpus(
        RemoteTarget(ssh_host="host"),
        slug="demo-lab",
        actor="seed_demo_corpus",
        remote_dir="/srv/fermplot/corpus/company_history_1k",
        runner=runner,
        follow=follow,
    )
    assert len(runner.calls) == 1
    assert followed["log_path"] == "/srv/fermplot/corpus/load-company_history_1k.log"
    assert "already running" in capsys.readouterr().out


def test_a_non_zero_load_says_the_ledger_resumes():
    runner = _Runner([(0, b"idle\n"), (0, b"")])
    with pytest.raises(DemoCorpusError, match="resumable"):
        load_remote_corpus(
            RemoteTarget(ssh_host="host"),
            slug="demo-lab",
            actor="seed_demo_corpus",
            remote_dir="/srv/fermplot/corpus/company_history_1k",
            runner=runner,
            follow=lambda *args, **kwargs: 1,
        )


def test_company_full_never_asks_for_a_password(monkeypatch, tmp_path):
    (tmp_path / "manifest.jsonl").write_text("{}\n")
    monkeypatch.setattr(
        "app.db.seed_demo_corpus._resolve_password",
        lambda: pytest.fail("company-full must not prompt for a password"),
    )
    seen = {}
    monkeypatch.setattr(
        "app.db.seed_demo_corpus.seed_company_corpus",
        lambda target, **kwargs: seen.update(kwargs),
    )
    code = main(
        [
            "--profile",
            "company-full",
            "--skip-workspace",
            "--corpus-dir",
            str(tmp_path),
        ]
    )
    assert code == 0
    assert seen["slug"] == DEMO_WORKSPACE_SLUG
    assert seen["actor"] == "seed_demo_corpus"
    assert seen["corpus_dir"] == tmp_path


def test_generation_refuses_a_corpus_directory_git_tracks(tmp_path, monkeypatch):
    """Should never drop 70 MB of generated CSVs into a tracked path."""
    seen = {}

    def refuse(corpus_dir):
        seen["corpus_dir"] = corpus_dir
        raise RuntimeError(f"refusing company corpus generation: {corpus_dir} is not ignored")

    monkeypatch.setattr(
        "scripts.synth_data.demo_bootstrap._require_ignored_full_corpus_path", refuse
    )
    with pytest.raises(DemoCorpusError, match="not ignored"):
        ensure_local_corpus(tmp_path / "tracked")
    # The guard sees the directory being written, not the module-level default.
    assert seen["corpus_dir"] == tmp_path / "tracked"
