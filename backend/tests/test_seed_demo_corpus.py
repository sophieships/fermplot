"""Tests for the demo-corpus uploader that runs on the operator's machine."""

import json
import shlex
import subprocess
from pathlib import Path

import pytest

from app.db.seed_demo_corpus import (
    CORPUS_FILES,
    DEMO_WORKSPACE_SLUG,
    DemoCorpusError,
    DemoSeedApi,
    RemoteTarget,
    Response,
    corpus_paths,
    default_sample_data_root,
    encode_multipart,
    ensure_remote_workspace,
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
