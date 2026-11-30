"""Tests for the demo-corpus uploader that runs on the operator's machine."""

import json
import os
import shlex
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.core.demo_access import DEMO_WORKSPACE_SLUG
from app.db.seed_demo_corpus import (
    CORPUS_FILES,
    STATUS_MARKER,
    DemoCorpusError,
    DemoSeedApi,
    RemoteTarget,
    Response,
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
from app.kernel.wire import IDEMPOTENCY_KEY_PATTERN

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


def _accepted(run_id):
    return _json_response(202, {"run_id": run_id, "job_id": f"job-{run_id}", "is_duplicate": False})


def _job(status):
    return _json_response(200, {"id": "job", "status": status})


def _anchored(run_id):
    return _json_response(200, {"id": run_id})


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
    paths = corpus_paths(default_sample_data_root())

    assert len(paths) == len(CORPUS_FILES) == 10
    assert all(path.is_file() for path in paths)


def test_missing_corpus_files_are_reported_together():
    with pytest.raises(DemoCorpusError, match="Missing corpus files"):
        corpus_paths(Path("/nonexistent/sample-data/v2"))


def test_multipart_body_carries_the_filename_the_run_is_named_after():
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
    assert retry_after_seconds(Response(429, headers, b"")) == expected


def test_login_sends_no_origin_and_returns_the_workspaces():
    api, transport = _api(
        [_json_response(200, {"workspaces": [{"id": WORKSPACE_ID, "slug": "x"}]})]
    )

    workspaces = api.login("operator@example.com", "hunter2")

    sent = transport.sent[0]
    assert sent["url"] == "https://beta.example.com/api/auth/login"
    assert "Origin" not in sent["headers"] and "Referer" not in sent["headers"]
    assert workspaces == [{"id": WORKSPACE_ID, "slug": "x"}]


def test_a_refused_sign_in_never_echoes_the_password():
    api, _ = _api([_json_response(401, {"detail": {"code": "invalid_credentials"}})])

    with pytest.raises(DemoCorpusError) as excinfo:
        api.login("operator@example.com", "hunter2")

    assert "hunter2" not in str(excinfo.value)
    assert "401" in str(excinfo.value)


def test_selecting_the_demo_workspace_by_slug():
    workspaces = [
        {"id": "other", "slug": "default"},
        {"id": WORKSPACE_ID, "slug": DEMO_WORKSPACE_SLUG},
    ]

    assert select_workspace(workspaces, DEMO_WORKSPACE_SLUG) == WORKSPACE_ID


def test_a_missing_demo_workspace_names_what_is_reachable():
    with pytest.raises(DemoCorpusError, match="default"):
        select_workspace([{"id": "other", "slug": "default"}], DEMO_WORKSPACE_SLUG)


def test_every_upload_carries_the_workspace_header(tmp_path):
    paths = _corpus(tmp_path)
    api, transport = _api(
        [
            _json_response(200, {"runs": []}),
            _accepted("r1"),
            _accepted("r2"),
            _job("completed"),
            _anchored("r1"),
            _job("completed"),
            _anchored("r2"),
        ]
    )

    outcomes = seed_uploads(api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0)

    assert [outcome.state for outcome in outcomes] == ["uploaded", "uploaded"]
    assert len(transport.sent) == 7
    assert all(sent["headers"]["X-Workspace-ID"] == WORKSPACE_ID for sent in transport.sent)


def test_files_already_seeded_are_skipped(tmp_path, capsys):
    paths = _corpus(tmp_path)
    api, transport = _api(
        [
            _json_response(
                200,
                {
                    "runs": [
                        {
                            "id": "r1",
                            "name": "run_1001_clean",
                            "origin_ts_utc": "2026-08-23T18:00:00Z",
                        }
                    ],
                    "total": 1,
                },
            ),
            _accepted("r2"),
            _job("completed"),
            _anchored("r2"),
        ]
    )

    outcomes = seed_uploads(api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0)

    assert [outcome.state for outcome in outcomes] == ["present", "uploaded"]
    present, uploaded = (line.split() for line in capsys.readouterr().out.splitlines())
    assert present == ["run_1001_clean", "present", "already", "seeded"]
    assert uploaded[:2] == ["run_1002_do_probe_spike", "uploaded"]
    assert [(sent["method"], sent["url"]) for sent in transport.sent] == [
        ("GET", "https://beta.example.com/api/runs?limit=200&offset=0"),
        ("POST", "https://beta.example.com/api/upload"),
        ("GET", "https://beta.example.com/api/ingestions/job-r2"),
        ("PATCH", "https://beta.example.com/api/runs/r2"),
    ]


def test_a_duplicate_short_circuit_counts_as_success(tmp_path):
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


@pytest.mark.parametrize(("header", "wait"), [("7", 7.0), ("tomorrow", 60.0)])
def test_a_rate_limited_upload_waits_the_advertised_interval_and_retries(
    tmp_path, capsys, header, wait
):
    paths = _corpus(tmp_path, names=("run_1001_clean.csv",))
    api, transport = _api(
        [
            _json_response(200, {"runs": []}),
            Response(429, {"Retry-After": header}, b'{"detail":"rate limit exceeded"}'),
            _accepted("r1"),
            _job("completed"),
            _anchored("r1"),
        ]
    )
    slept = []

    outcomes = seed_uploads(api, WORKSPACE_ID, paths, sleep=slept.append, pace_seconds=0)

    assert slept == [wait]
    first, retried = (sent["headers"] for sent in transport.sent if sent["method"] == "POST")
    assert first["Idempotency-Key"] == retried["Idempotency-Key"]
    if header == "tomorrow":
        output = capsys.readouterr().out
        assert "tomorrow" in output
        assert "not a positive number of seconds" in output
    assert outcomes[0].state == "uploaded"


def test_uploads_are_paced_between_files(tmp_path):
    paths = _corpus(tmp_path)
    api, _ = _api(
        [
            _json_response(200, {"runs": []}),
            _accepted("r1"),
            _accepted("r2"),
            _job("completed"),
            _anchored("r1"),
            _job("completed"),
            _anchored("r2"),
        ]
    )
    slept = []

    seed_uploads(api, WORKSPACE_ID, paths, sleep=slept.append, pace_seconds=13)

    assert slept == [13]


@pytest.mark.parametrize("body", [b'{"detail":"Failed to process CSV"}', b"broken response"])
def test_a_rejected_upload_is_a_failure(tmp_path, body):
    paths = _corpus(tmp_path, names=("run_1001_clean.csv",))
    api, _ = _api(
        [
            _json_response(200, {"runs": []}),
            Response(400, {}, body),
        ]
    )

    outcomes = seed_uploads(api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0)

    assert outcomes[0].ok is False
    assert "400" in outcomes[0].detail
    if body == b"broken response":
        assert "broken response" in outcomes[0].detail
        assert "Expecting value" in outcomes[0].detail


SEED_TIME = datetime(2026, 10, 11, 12, 0, tzinfo=UTC)


def _two_day_run(tmp_path):
    path = tmp_path / "run_1001_clean.csv"
    path.write_text(
        "Time (h),OD 600,Time (h).1,pH\n0.0,0.7,0.0,7.0\n24.0,9.5,48.0,6.9\n36.0,12.1,,\n"
    )
    return [path]


def _patches(transport):
    return [
        (sent["url"], json.loads(sent["body"]))
        for sent in transport.sent
        if sent["method"] == "PATCH"
    ]


def test_a_fresh_upload_ends_at_the_seed_time_once_ingested(tmp_path):
    paths = _two_day_run(tmp_path)
    api, transport = _api(
        [
            _json_response(200, {"runs": [], "total": 0}),
            _accepted("r1"),
            _job("pending"),
            _job("running"),
            _job("completed"),
            _anchored("r1"),
        ]
    )
    slept = []

    outcomes = seed_uploads(
        api,
        WORKSPACE_ID,
        paths,
        sleep=slept.append,
        pace_seconds=0,
        seed_time=SEED_TIME,
        poll_seconds=5,
    )

    assert outcomes[0].state == "uploaded"
    assert "anchored at 2026-10-09T12:00:00+00:00" in outcomes[0].detail
    assert slept == [5, 5]
    assert transport.sent[-2]["url"] == "https://beta.example.com/api/ingestions/job-r1"
    assert IDEMPOTENCY_KEY_PATTERN.fullmatch(transport.sent[-1]["headers"]["Idempotency-Key"])
    assert _patches(transport) == [
        (
            "https://beta.example.com/api/runs/r1",
            {"origin_ts_utc": "2026-10-09T12:00:00+00:00"},
        )
    ]


def test_a_seeded_run_without_an_origin_is_anchored_without_a_new_upload(tmp_path):
    paths = _two_day_run(tmp_path)
    api, transport = _api(
        [
            _json_response(
                200,
                {
                    "runs": [{"id": "r1", "name": "run_1001_clean", "origin_ts_utc": None}],
                    "total": 1,
                },
            ),
            _anchored("r1"),
        ]
    )

    outcomes = seed_uploads(
        api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0, seed_time=SEED_TIME
    )

    assert outcomes[0].state == "present"
    assert outcomes[0].ok is True
    assert [sent["method"] for sent in transport.sent] == ["GET", "PATCH"]
    assert _patches(transport) == [
        (
            "https://beta.example.com/api/runs/r1",
            {"origin_ts_utc": "2026-10-09T12:00:00+00:00"},
        )
    ]


def test_a_seeded_run_with_an_origin_is_left_alone(tmp_path):
    paths = _two_day_run(tmp_path)
    api, transport = _api(
        [
            _json_response(
                200,
                {
                    "runs": [
                        {
                            "id": "r1",
                            "name": "run_1001_clean",
                            "origin_ts_utc": "2026-08-23T18:00:00Z",
                        }
                    ],
                    "total": 1,
                },
            ),
        ]
    )

    outcomes = seed_uploads(
        api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0, seed_time=SEED_TIME
    )

    assert outcomes[0].state == "present"
    assert len(transport.sent) == 1


def test_a_seeded_run_on_a_later_page_is_found(tmp_path):
    paths = _two_day_run(tmp_path)
    first_page = [
        {"id": f"c{index}", "name": f"company_{index}", "origin_ts_utc": "2026-01-01T00:00:00Z"}
        for index in range(200)
    ]
    api, transport = _api(
        [
            _json_response(200, {"runs": first_page, "total": 201}),
            _json_response(
                200,
                {
                    "runs": [{"id": "r1", "name": "run_1001_clean", "origin_ts_utc": None}],
                    "total": 201,
                },
            ),
            _anchored("r1"),
        ]
    )

    outcomes = seed_uploads(
        api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0, seed_time=SEED_TIME
    )

    assert outcomes[0].state == "present"
    assert transport.sent[1]["url"] == "https://beta.example.com/api/runs?limit=200&offset=200"
    assert [url for url, _ in _patches(transport)] == ["https://beta.example.com/api/runs/r1"]


def test_a_refused_anchor_is_a_failure(tmp_path):
    paths = _two_day_run(tmp_path)
    api, _ = _api(
        [
            _json_response(200, {"runs": [], "total": 0}),
            _accepted("r1"),
            _job("completed"),
            _json_response(403, {"detail": "workspace_permission_denied"}),
        ]
    )

    outcomes = seed_uploads(
        api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0, seed_time=SEED_TIME
    )

    assert outcomes[0].state == "failed"
    assert outcomes[0].ok is False
    assert "HTTP 403" in outcomes[0].detail
    assert "workspace_permission_denied" in outcomes[0].detail


def test_a_failed_ingestion_is_not_anchored(tmp_path):
    paths = _two_day_run(tmp_path)
    api, transport = _api(
        [
            _json_response(200, {"runs": [], "total": 0}),
            _accepted("r1"),
            _job("dead_letter"),
        ]
    )

    outcomes = seed_uploads(
        api, WORKSPACE_ID, paths, sleep=lambda _: None, pace_seconds=0, seed_time=SEED_TIME
    )

    assert outcomes[0].ok is False
    assert "ingestion dead_letter" in outcomes[0].detail
    assert _patches(transport) == []


def test_an_ingestion_still_running_at_the_timeout_asks_for_a_re_run(tmp_path):
    paths = _two_day_run(tmp_path)
    api, transport = _api(
        [
            _json_response(200, {"runs": [], "total": 0}),
            _accepted("r1"),
            _job("running"),
            _job("running"),
            _job("running"),
        ]
    )
    slept = []

    outcomes = seed_uploads(
        api,
        WORKSPACE_ID,
        paths,
        sleep=slept.append,
        pace_seconds=0,
        seed_time=SEED_TIME,
        poll_seconds=5,
        ingestion_timeout_seconds=10,
    )

    assert outcomes[0].ok is False
    assert "re-run to anchor it" in outcomes[0].detail
    assert slept == [5, 5]
    assert _patches(transport) == []


def test_the_remote_command_quotes_operator_supplied_values():
    target = RemoteTarget(ssh_host="host", deploy_dir="/srv/deploy dir", compose="docker compose")

    hostile = "op'; rm -rf /;'@example.com"

    argv = remote_workspace_command(hostile, DEMO_WORKSPACE_SLUG, target)

    assert argv[:2] == ["ssh", "host"]
    assert f"cd {shlex.quote('/srv/deploy dir')} && docker compose exec -T backend" in argv[2]
    assert f"--email {shlex.quote(hostile)}" in argv[2]
    assert "python -m app.db.ensure_demo_workspace" in argv[2]


def test_a_failed_remote_step_stops_before_any_upload():
    def runner(argv, check):
        return subprocess.CompletedProcess(argv, returncode=3)

    with pytest.raises(DemoCorpusError, match="exited 3"):
        ensure_remote_workspace(
            "op@example.com", DEMO_WORKSPACE_SLUG, RemoteTarget(), runner=runner
        )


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
    assert _parse_args([]).profile == "qa"
    assert _parse_args(["--profile", "company-full"]).profile == "company-full"
    assert _parse_args([]).corpus_dir.name == "company_history_1k"


def test_the_cli_starts_on_an_operator_machine_without_a_database():
    env = {key: value for key, value in os.environ.items() if key != "DATABASE_URL"}
    result = subprocess.run(
        [sys.executable, "-m", "app.db.seed_demo_corpus", "--help"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("usage:")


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
    assert status == 1
    assert len(lines) == 1
    assert "nonsense" in lines[0]
    assert "invalid literal for int()" in lines[0]


@pytest.mark.parametrize("raw_status", ["0", "nonsense"])
def test_following_prints_each_line_once_and_returns_the_exit_status(capsys, raw_status):
    runner = _Runner(
        [
            (0, b"first\nsecond\n"),
            (0, b"third\n"),
            (0, f"fourth\n{STATUS_MARKER}{raw_status}\n".encode()),
        ]
    )
    status = follow_remote_load(
        RemoteTarget(),
        log_path="/srv/log",
        runner=runner,
        sleep=lambda _: None,
        clock=lambda: 0.0,
    )
    output = capsys.readouterr().out.splitlines()
    assert output[:4] == ["first", "second", "third", "fourth"]
    if raw_status == "0":
        assert status == 0
        assert len(output) == 4
    else:
        assert status != 0
        assert "nonsense" in output[4]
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
    seen = {}

    def refuse(corpus_dir):
        seen["corpus_dir"] = corpus_dir
        raise RuntimeError(f"refusing company corpus generation: {corpus_dir} is not ignored")

    monkeypatch.setattr(
        "scripts.synth_data.demo_bootstrap._require_ignored_full_corpus_path", refuse
    )
    with pytest.raises(DemoCorpusError, match="not ignored"):
        ensure_local_corpus(tmp_path / "tracked")
    assert seen["corpus_dir"] == tmp_path / "tracked"
