"""Seed the ``Demo Lab`` workspace with the synthetic demo corpus, from a checkout.

The workspace row is written in the container over ``ssh``. ``--profile qa``
(default) then uploads ten v2 CSVs over HTTPS through ``POST /api/upload``;
``--profile company-full`` generates the 1,000-run corpus, copies it to the
deploy host, and runs ``app.db.load_demo_corpus`` detached in the container.
Each QA run's origin is declared so that it ends when the seeder runs.
Re-running is safe: the workspace is adopted, already-loaded runs are not
uploaded again, and one that still has no origin is anchored to the new run time.
The run listing leaves out archived runs, so an archived QA run is uploaded again.
"""

from __future__ import annotations

import argparse
import csv
import getpass
import json
import os
import shlex
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any, Protocol

from app.core.clock import utc_now
from app.core.csv_processor import TIME_HOURS_HEADER
from app.core.demo_access import demo_workspace_slug
from app.core.ingestion_status import INGESTION_ACTIVE

DEFAULT_BASE_URL = "https://alpha.fermplot.com"
DEFAULT_SSH_HOST = "fermplot-alpha"
DEFAULT_DEPLOY_DIR = "/srv/fermplot/deploy"
DEFAULT_COMPOSE = (
    "docker compose --env-file .env.prod -f docker-compose.base.yml -f docker-compose.prod.yml"
)
EMAIL_ENV = "DEMO_SEED_EMAIL"
BOOTSTRAP_EMAIL_ENV = "BOOTSTRAP_ADMIN_EMAIL"
# No BOOTSTRAP_ADMIN_PASSWORD fallback: a variable left over from the bootstrap
# step would sign in as the wrong account without the operator noticing.
PASSWORD_ENV = "DEMO_SEED_PASSWORD"

CORPUS_FILES: tuple[str, ...] = (
    "qa/run_1001_clean.csv",
    "qa/run_1002_do_probe_spike.csv",
    "qa/run_1003_ph_probe_flatline.csv",
    "qa/run_1004_temp_warmup.csv",
    "qa/run_1005_negative_glucose.csv",
    "qa/run_1006_range_excursion.csv",
    "qa/run_1007_dropout.csv",
    "comparison_screen/run_2001_comparison_run_01.csv",
    "comparison_screen/run_2002_comparison_run_02.csv",
    "comparison_screen/run_2003_comparison_run_03.csv",
)

# RATE_LIMIT_UPLOAD defaults to 5/minute; pacing keeps ten uploads under it.
DEFAULT_PACE_SECONDS = 13.0
DEFAULT_RETRY_AFTER_SECONDS = 60.0
MAX_RATE_LIMIT_RETRIES = 4
RUN_PAGE_LIMIT = 200
DEFAULT_INGESTION_POLL_SECONDS = 5.0
DEFAULT_INGESTION_TIMEOUT_SECONDS = 10 * 60

QA_PROFILE = "qa"
COMPANY_FULL_PROFILE = "company-full"
PROFILES = (QA_PROFILE, COMPANY_FULL_PROFILE)
FULL_CORPUS_NAME = "company_history_1k"
# Host side of docker-compose.prod.yml's `/corpus:ro` bind.
DEFAULT_CORPUS_HOST_DIR = "/srv/fermplot/corpus"
CONTAINER_CORPUS_DIR = "/corpus"
# macOS's bundled openrsync fails on some trees; Homebrew's rsync is used when present.
HOMEBREW_RSYNC = Path("/opt/homebrew/bin/rsync")
# Bounds how long this command follows the detached load, not how long the load
# may take; a 1,000-run load measured ~3 h on an M-series Mac and a t4g.medium is slower.
DEFAULT_LOAD_POLL_SECONDS = 20.0
DEFAULT_LOAD_TIMEOUT_SECONDS = 12 * 60 * 60
STATUS_MARKER = "__fermplot_load_status__"


class DemoCorpusError(RuntimeError):
    """Raised when the demo corpus cannot be seeded."""


@dataclass(frozen=True)
class Response:
    """One HTTP response, decoupled from the transport that produced it."""

    status: int
    headers: Mapping[str, str]
    body: bytes

    def header(self, name: str) -> str | None:
        """Return one header's value, matched without regard to case."""
        wanted = name.lower()
        for key, value in self.headers.items():
            if key.lower() == wanted:
                return value
        return None

    def json(self) -> Any:
        """Decode the body as JSON.

        Raises:
            DemoCorpusError: If the body is not JSON.
        """
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DemoCorpusError(f"Expected JSON from the API, got {self.body[:200]!r}") from exc

    def detail(self) -> str:
        """Return a short, printable description of a failure response."""
        try:
            payload = json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return f"{self.body[:200].decode('utf-8', 'replace')} (not JSON: {exc})"
        return json.dumps(payload.get("detail", payload))[:200]


class Transport(Protocol):
    """Sends one request and returns the response, carrying the session cookies."""

    def send(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> Response:
        """Perform the request, following the transport's own cookie policy."""


USER_AGENT = "fermplot-seed-demo-corpus/1 (+https://github.com/sophieships/fermplot)"


class UrllibTransport:
    """Standard-library transport whose cookie jar holds the session cookies."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            urllib.request.HTTPCookieProcessor(CookieJar()),
        )
        # Cloudflare's Browser Integrity Check answers urllib's default
        # ``Python-urllib/x.y`` agent with a 403 before the request reaches the origin.
        self._opener.addheaders = [("User-Agent", USER_AGENT)]

    def send(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes | None,
    ) -> Response:
        """Perform the request, returning error responses instead of raising.

        Raises:
            DemoCorpusError: If the deployment could not be reached at all.
        """
        request = urllib.request.Request(url, data=body, method=method)
        for key, value in headers.items():
            request.add_header(key, value)
        try:
            with self._opener.open(request) as raw:
                return Response(raw.status, dict(raw.headers), raw.read())
        except urllib.error.HTTPError as exc:
            return Response(exc.code, dict(exc.headers), exc.read())
        except urllib.error.URLError as exc:
            raise DemoCorpusError(f"Cannot reach {url}: {exc.reason}") from exc


def encode_multipart(filename: str, content: bytes) -> tuple[str, bytes]:
    """Encode one CSV as the ``file`` part of a multipart upload body.

    Returns:
        The ``Content-Type`` header value and the encoded body.
    """
    boundary = f"----fermplot-demo-{uuid.uuid4().hex}"
    marker = boundary.encode("ascii")
    body = b"".join(
        (
            b"--",
            marker,
            b'\r\nContent-Disposition: form-data; name="file"; filename="',
            filename.encode("utf-8"),
            b'"\r\nContent-Type: text/csv\r\n\r\n',
            content,
            b"\r\n--",
            marker,
            b"--\r\n",
        )
    )
    return f"multipart/form-data; boundary={boundary}", body


def retry_after_seconds(response: Response, default: float = DEFAULT_RETRY_AFTER_SECONDS) -> float:
    """Return how long a 429 asked the client to wait; HTTP-date forms fall back to the default."""
    raw = response.header("Retry-After")
    if raw is None:
        return default
    try:
        seconds = float(raw.strip())
    except ValueError:
        return default
    return seconds if seconds > 0 else default


def corpus_paths(sample_data_root: Path, names: Sequence[str] = CORPUS_FILES) -> list[Path]:
    """Resolve the corpus file names under a sample-data root.

    Raises:
        DemoCorpusError: If any file is missing.
    """
    paths = [sample_data_root / name for name in names]
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise DemoCorpusError(
            "Missing corpus files:\n  "
            + "\n  ".join(missing)
            + "\nPass --sample-data pointing at backend/sample-data/v2 in a checkout."
        )
    return paths


def default_sample_data_root() -> Path:
    """Return ``backend/sample-data/v2`` as seen from this module's checkout."""
    return Path(__file__).resolve().parents[2] / "sample-data" / "v2"


def run_duration_hours(path: Path) -> float:
    """Return the largest elapsed hour in any of a CSV's ``Time (h)`` columns.

    Raises:
        DemoCorpusError: If the file has no ``Time (h)`` column or a cell in one
            is not a number.
    """
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        header = next(reader, [])
        columns = [index for index, name in enumerate(header) if TIME_HOURS_HEADER.search(name)]
        if not columns:
            raise DemoCorpusError(f"{path.name} has no 'Time (h)' column.")
        longest: float | None = None
        for line_number, row in enumerate(reader, start=2):
            for index in columns:
                cell = row[index].strip() if index < len(row) else ""
                if not cell:
                    continue
                try:
                    hours = float(cell)
                except ValueError:
                    raise DemoCorpusError(
                        f"{path.name} line {line_number}, column {header[index]!r}: "
                        f"{cell!r} is not a number of hours."
                    ) from None
                longest = hours if longest is None else max(longest, hours)
    if longest is None:
        raise DemoCorpusError(f"{path.name} has no elapsed hours to place the run with.")
    return longest


@dataclass(frozen=True)
class ExistingRun:
    """A run already in the workspace; ``origin_ts_utc`` is None while it is unanchored."""

    id: str
    origin_ts_utc: str | None


class DemoSeedApi:
    """The API calls the seeder makes, against one deployment."""

    def __init__(self, base_url: str, transport: Transport) -> None:
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    def _url(self, path: str) -> str:
        return f"{self._base_url}{path}"

    def login(self, email: str, password: str) -> list[dict[str, Any]]:
        """Sign in and return the ``workspaces`` list from the principal payload.

        Raises:
            DemoCorpusError: If sign-in was refused.
        """
        body = json.dumps({"email": email, "password": password}).encode("utf-8")
        response = self._transport.send(
            "POST",
            self._url("/api/auth/login"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            body=body,
        )
        if response.status != 200:
            raise DemoCorpusError(
                f"Sign-in as {email} failed with HTTP {response.status}: {response.detail()}"
            )
        workspaces = response.json().get("workspaces") or []
        return list(workspaces)

    def existing_runs(self, workspace_id: str) -> dict[str, ExistingRun]:
        """Return every run already in a workspace, by name.

        Raises:
            DemoCorpusError: If the listing was refused.
        """
        runs: dict[str, ExistingRun] = {}
        offset = 0
        while True:
            response = self._transport.send(
                "GET",
                self._url(f"/api/runs?limit={RUN_PAGE_LIMIT}&offset={offset}"),
                headers={"Accept": "application/json", "X-Workspace-ID": workspace_id},
                body=None,
            )
            if response.status != 200:
                raise DemoCorpusError(
                    f"Listing runs failed with HTTP {response.status}: {response.detail()}"
                )
            payload = response.json()
            page = payload.get("runs", [])
            for run in page:
                runs[run["name"]] = ExistingRun(str(run["id"]), run.get("origin_ts_utc"))
            offset += len(page)
            if not page or offset >= int(payload.get("total", 0)):
                return runs

    def ingestion_status(self, workspace_id: str, job_id: str) -> str:
        """Return the status of one ingestion job.

        Raises:
            DemoCorpusError: If the job could not be read.
        """
        response = self._transport.send(
            "GET",
            self._url(f"/api/ingestions/{job_id}"),
            headers={"Accept": "application/json", "X-Workspace-ID": workspace_id},
            body=None,
        )
        if response.status != 200:
            raise DemoCorpusError(
                f"Reading ingestion job {job_id} failed with HTTP {response.status}: "
                f"{response.detail()}"
            )
        return str(response.json()["status"])

    def declare_origin(
        self, workspace_id: str, run_id: str, origin: datetime, key: str
    ) -> Response:
        """Declare the absolute time a run's elapsed hours count from, under ``key``."""
        return self._transport.send(
            "PATCH",
            self._url(f"/api/runs/{run_id}"),
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-Workspace-ID": workspace_id,
                "Idempotency-Key": key,
            },
            body=json.dumps({"origin_ts_utc": origin.isoformat()}).encode("utf-8"),
        )

    def upload(self, workspace_id: str, path: Path, key: str) -> Response:
        """Upload one CSV into a workspace through the public upload endpoint under ``key``."""
        content_type, body = encode_multipart(path.name, path.read_bytes())
        return self._transport.send(
            "POST",
            self._url("/api/upload"),
            headers={
                "Accept": "application/json",
                "Content-Type": content_type,
                "X-Workspace-ID": workspace_id,
                "Idempotency-Key": key,
            },
            body=body,
        )


def select_workspace(workspaces: Iterable[Mapping[str, Any]], slug: str) -> str:
    """Return the ID of the workspace with a given slug.

    Raises:
        DemoCorpusError: If the account cannot reach that workspace.
    """
    for workspace in workspaces:
        if workspace.get("slug") == slug:
            return str(workspace["id"])
    reachable = ", ".join(sorted(str(item.get("slug")) for item in workspaces)) or "none"
    raise DemoCorpusError(
        f"The signed-in account cannot reach workspace {slug!r} (it can reach: {reachable}). "
        "Run the container-side step for the same address."
    )


@dataclass
class UploadOutcome:
    """What happened to one corpus file; ``state`` is uploaded, duplicate, present or failed.

    ``run_id`` and ``job_id`` name the run to anchor and the ingestion to wait for.
    """

    name: str
    state: str
    detail: str = ""
    run_id: str | None = None
    job_id: str | None = None

    @property
    def ok(self) -> bool:
        """Whether this file needs no further operator action."""
        return self.state != "failed"

    def line(self) -> str:
        """Return the one line printed for this file."""
        suffix = f"  {self.detail}" if self.detail else ""
        return f"  {self.name:<34} {self.state}{suffix}"


def _upload_with_retry(
    api: DemoSeedApi,
    workspace_id: str,
    path: Path,
    *,
    sleep: Callable[[float], None],
) -> UploadOutcome:
    """Upload one file, waiting out the upload rate limit rather than failing on it."""
    name = path.stem
    key = str(uuid.uuid4())
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        response = api.upload(workspace_id, path, key)
        if response.status == 429:
            if attempt == MAX_RATE_LIMIT_RETRIES:
                return UploadOutcome(name, "failed", "rate limited after repeated retries")
            seconds = retry_after_seconds(response, default=0)
            wait = seconds or DEFAULT_RETRY_AFTER_SECONDS
            raw = response.header("Retry-After")
            note = ""
            if raw is not None and not seconds:
                note = f" (Retry-After {raw!r} is not a positive number of seconds)"
            print(f"  {name:<34} rate limited; waiting {wait:.0f}s{note}")
            sleep(wait)
            continue
        if response.status not in (200, 202):
            return UploadOutcome(name, "failed", f"HTTP {response.status}: {response.detail()}")
        payload = response.json()
        run_id = payload.get("run_id")
        if payload.get("is_duplicate"):
            return UploadOutcome(name, "duplicate", f"run_id={run_id}")
        return UploadOutcome(
            name,
            "uploaded",
            f"run_id={run_id}",
            run_id=run_id,
            job_id=payload.get("job_id"),
        )
    raise AssertionError("unreachable: the retry loop always returns")


def _wait_for_ingestion(
    api: DemoSeedApi,
    workspace_id: str,
    job_id: str,
    *,
    sleep: Callable[[float], None],
    poll_seconds: float,
    timeout_seconds: float,
) -> str:
    """Poll one ingestion job until it leaves pending and running, and return its status."""
    waited = 0.0
    while True:
        status = api.ingestion_status(workspace_id, job_id)
        if not INGESTION_ACTIVE.holds(status) or waited >= timeout_seconds:
            return status
        sleep(poll_seconds)
        waited += poll_seconds


def _anchor(
    api: DemoSeedApi,
    workspace_id: str,
    path: Path,
    outcome: UploadOutcome,
    seed_time: datetime,
    *,
    sleep: Callable[[float], None],
    poll_seconds: float,
    timeout_seconds: float,
) -> None:
    """Declare the origin that makes a completed run end at the seed time.

    The declaration waits for the run's own ingestion to finish, because the
    worker reads the origin when it parses.
    """
    if outcome.run_id is None:
        return
    if outcome.job_id is not None:
        status = _wait_for_ingestion(
            api,
            workspace_id,
            outcome.job_id,
            sleep=sleep,
            poll_seconds=poll_seconds,
            timeout_seconds=timeout_seconds,
        )
        if INGESTION_ACTIVE.holds(status):
            outcome.state = "failed"
            outcome.detail += (
                f"  ingestion still {status} after {timeout_seconds:.0f}s; re-run to anchor it"
            )
            return
        if status != "completed":
            outcome.state = "failed"
            outcome.detail += f"  ingestion {status}"
            return
    origin = seed_time - timedelta(hours=run_duration_hours(path))
    response = api.declare_origin(workspace_id, outcome.run_id, origin, str(uuid.uuid4()))
    if response.status != 200:
        outcome.state = "failed"
        outcome.detail += f"  anchoring refused: HTTP {response.status}: {response.detail()}"
        return
    outcome.detail += f"  anchored at {origin.isoformat()}"


def seed_uploads(
    api: DemoSeedApi,
    workspace_id: str,
    paths: Sequence[Path],
    *,
    sleep: Callable[[float], None] = time.sleep,
    pace_seconds: float = DEFAULT_PACE_SECONDS,
    seed_time: datetime | None = None,
    poll_seconds: float = DEFAULT_INGESTION_POLL_SECONDS,
    ingestion_timeout_seconds: float = DEFAULT_INGESTION_TIMEOUT_SECONDS,
) -> list[UploadOutcome]:
    """Upload every corpus file that is not already a run in the workspace.

    Every run uploaded now, and every run already present without an origin, is
    anchored so that it ends at ``seed_time``: every QA run is ``completed``, so
    none may end in the future.

    Returns:
        One outcome per file, in the same order.
    """
    seed_time = seed_time or utc_now()
    existing = api.existing_runs(workspace_id)
    outcomes: list[UploadOutcome] = []
    uploaded_any = False
    for path in paths:
        present = existing.get(path.stem)
        if present is not None:
            unanchored = present.origin_ts_utc is None
            outcomes.append(
                UploadOutcome(
                    path.stem,
                    "present",
                    "already seeded",
                    run_id=present.id if unanchored else None,
                )
            )
            continue
        if uploaded_any and pace_seconds > 0:
            sleep(pace_seconds)
        outcome = _upload_with_retry(api, workspace_id, path, sleep=sleep)
        uploaded_any = True
        outcomes.append(outcome)
    for path, outcome in zip(paths, outcomes, strict=True):
        if outcome.ok:
            _anchor(
                api,
                workspace_id,
                path,
                outcome,
                seed_time,
                sleep=sleep,
                poll_seconds=poll_seconds,
                timeout_seconds=ingestion_timeout_seconds,
            )
    for outcome in outcomes:
        print(outcome.line())
    return outcomes


@dataclass(frozen=True)
class RemoteTarget:
    """Where the container-side step runs; ``compose`` is used verbatim on the remote shell."""

    ssh_host: str = DEFAULT_SSH_HOST
    deploy_dir: str = DEFAULT_DEPLOY_DIR
    compose: str = DEFAULT_COMPOSE


def remote_workspace_command(email: str, slug: str, target: RemoteTarget) -> list[str]:
    """Build the ``ssh`` argv that creates the workspace inside the container."""
    remote = (
        f"cd {shlex.quote(target.deploy_dir)} && {target.compose} exec -T backend "
        f"python -m app.db.ensure_demo_workspace --email {shlex.quote(email)} "
        f"--workspace-slug {shlex.quote(slug)}"
    )
    return ["ssh", target.ssh_host, remote]


def ensure_remote_workspace(
    email: str,
    slug: str,
    target: RemoteTarget,
    *,
    runner: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
) -> None:
    """Run the container-side workspace step over ``ssh``.

    Raises:
        DemoCorpusError: If ``ssh`` or the remote command failed.
    """
    argv = remote_workspace_command(email, slug, target)
    print(f"Ensuring workspace {slug!r} on {target.ssh_host} ...")
    completed = runner(argv, check=False)
    if completed.returncode != 0:
        raise DemoCorpusError(
            f"The container-side workspace step exited {completed.returncode}. "
            "Fix it there, then re-run; the uploads have not started."
        )


def generated_corpus_dir(corpus_name: str = FULL_CORPUS_NAME) -> Path:
    """Return ``backend/generated-data/<corpus_name>`` in this checkout."""
    return Path(__file__).resolve().parents[2] / "generated-data" / corpus_name


def ensure_local_corpus(corpus_dir: Path) -> Path:
    """Generate the company-history corpus into ``corpus_dir`` unless a manifest is already there.

    Returns:
        The corpus manifest path.

    Raises:
        DemoCorpusError: If the generator is not importable (it ships only in a
            checkout) or the output path is not ignored by git.
    """
    manifest = corpus_dir / "manifest.jsonl"
    if manifest.is_file():
        print(f"Using the corpus already generated at {corpus_dir}.")
        return manifest
    try:
        from scripts.synth_data.campaign_factory import build_campaign
        from scripts.synth_data.demo_bootstrap import _require_ignored_full_corpus_path
        from scripts.synth_data.models import RunRecipe
        from scripts.synth_data.simulator import simulate_campaign
    except ImportError as exc:
        raise DemoCorpusError(
            "The corpus generator is not importable. Run this from a checkout "
            f"(cd backend && uv run python -m app.db.seed_demo_corpus): {exc}"
        ) from None
    try:
        _require_ignored_full_corpus_path(corpus_dir)
    except RuntimeError as exc:
        raise DemoCorpusError(str(exc)) from None
    print(f"Generating {FULL_CORPUS_NAME} into {corpus_dir} (a few minutes) ...")
    simulate_campaign(build_campaign(FULL_CORPUS_NAME), RunRecipe(), corpus_dir)
    if not manifest.is_file():
        raise DemoCorpusError(f"The generator wrote no manifest at {manifest}.")
    return manifest


def corpus_copy_command(
    corpus_dir: Path,
    target: RemoteTarget,
    remote_dir: str,
    *,
    rsync: Path = HOMEBREW_RSYNC,
) -> list[str]:
    """Build the rsync (or ``scp -r``) argv that copies a corpus directory onto the deploy host.

    The trailing slash on the source puts the directory's contents under
    ``remote_dir`` rather than nesting another directory inside it.
    """
    destination = f"{target.ssh_host}:{remote_dir}/"
    if rsync.is_file():
        return [str(rsync), "-az", "--delete", f"{corpus_dir}/", destination]
    if shutil.which("rsync") is not None:
        return ["rsync", "-az", "--delete", f"{corpus_dir}/", destination]
    return ["scp", "-r", f"{corpus_dir}/.", destination]


def push_corpus(
    corpus_dir: Path,
    target: RemoteTarget,
    *,
    corpus_host_dir: str = DEFAULT_CORPUS_HOST_DIR,
    corpus_name: str = FULL_CORPUS_NAME,
    runner: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
) -> str:
    """Create ``corpus_host_dir/corpus_name`` on the deploy host and copy the corpus into it.

    Returns:
        The remote directory the corpus now lives in.

    Raises:
        DemoCorpusError: If the directory could not be created (usually
            root-owned; the runbook's ``chown`` step) or the copy failed.
    """
    remote_dir = f"{corpus_host_dir.rstrip('/')}/{corpus_name}"
    print(f"Copying {corpus_dir} to {target.ssh_host}:{remote_dir} ...")
    made = runner(
        ["ssh", target.ssh_host, f"mkdir -p {shlex.quote(remote_dir)}"],
        check=False,
    )
    if made.returncode != 0:
        raise DemoCorpusError(
            f"Could not create {remote_dir} on {target.ssh_host} (exit "
            f"{made.returncode}). It is probably root-owned; see the ownership "
            "step in docs/ops/company-history-corpus.md."
        )
    copied = runner(corpus_copy_command(corpus_dir, target, remote_dir), check=False)
    if copied.returncode != 0:
        raise DemoCorpusError(
            f"Copying the corpus to {target.ssh_host} exited {copied.returncode}. "
            "Nothing has been loaded; fix the transfer and re-run."
        )
    return remote_dir


def remote_load_start_command(
    target: RemoteTarget,
    *,
    slug: str,
    actor: str,
    manifest: str,
    log_path: str,
) -> list[str]:
    """Build the ``ssh`` argv that starts the container load under ``setsid`` and returns at once.

    The load's exit status lands in a sibling ``.status`` file, which is how the
    poller tells "still running" from "finished".
    """
    inner = (
        f"{target.compose} exec -T backend python -m app.db.load_demo_corpus "
        f"--manifest {shlex.quote(manifest)} --workspace {shlex.quote(slug)} "
        f"--actor {shlex.quote(actor)}"
    )
    status_path = f"{log_path}.status"
    detached = shlex.quote(f"{inner}; echo $? > {shlex.quote(status_path)}")
    # The `{ ... & }` group keeps `&&` binding to the whole chain; a bare trailing
    # `&` would background `cd && rm && setsid` together and report success with
    # the deploy directory missing.
    remote = (
        f"cd {shlex.quote(target.deploy_dir)} && "
        f"rm -f {shlex.quote(log_path)} {shlex.quote(status_path)} && "
        f"{{ setsid nohup sh -c {detached} </dev/null "
        f">{shlex.quote(log_path)} 2>&1 & }} && echo started"
    )
    return ["ssh", target.ssh_host, remote]


def remote_load_probe_command(target: RemoteTarget) -> list[str]:
    """Build the ``ssh`` argv that reports whether a load is already running."""
    remote = (
        "if pgrep -f 'app[.]db[.]load_demo_corpus' >/dev/null 2>&1; "
        "then echo running; else echo idle; fi"
    )
    return ["ssh", target.ssh_host, remote]


def remote_load_poll_command(target: RemoteTarget, *, log_path: str, from_line: int) -> list[str]:
    """Build the ``ssh`` argv that returns new log lines and the exit status."""
    status_path = f"{log_path}.status"
    remote = (
        f"tail -n +{from_line} {shlex.quote(log_path)} 2>/dev/null; "
        f"if [ -f {shlex.quote(status_path)} ]; then "
        f"echo {shlex.quote(STATUS_MARKER)}$(cat {shlex.quote(status_path)}); fi"
    )
    return ["ssh", target.ssh_host, remote]


def _split_poll_output(stdout: str) -> tuple[list[str], int | None]:
    """Split one poll response into its new log lines and the exit status."""
    lines = stdout.splitlines()
    status: int | None = None
    if lines and lines[-1].startswith(STATUS_MARKER):
        raw = lines.pop().removeprefix(STATUS_MARKER).strip()
        try:
            status = int(raw)
        except ValueError as exc:
            lines.append(f"Invalid remote status {raw!r}: {exc}")
            status = 1
    return lines, status


def follow_remote_load(
    target: RemoteTarget,
    *,
    log_path: str,
    runner: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    poll_seconds: float = DEFAULT_LOAD_POLL_SECONDS,
    timeout_seconds: float = DEFAULT_LOAD_TIMEOUT_SECONDS,
) -> int:
    """Tail a detached load's log until it exits, and return its exit status.

    ``timeout_seconds`` bounds how long to follow, not how long the load may take.

    Raises:
        DemoCorpusError: If following timed out; the load keeps running on the host.
    """
    deadline = clock() + timeout_seconds
    next_line = 1
    while True:
        completed = runner(
            remote_load_poll_command(target, log_path=log_path, from_line=next_line),
            check=False,
            capture_output=True,
        )
        stdout = (completed.stdout or b"").decode("utf-8", "replace")
        lines, status = _split_poll_output(stdout)
        for line in lines:
            print(line)
        next_line += len(lines)
        if status is not None:
            return status
        if clock() >= deadline:
            raise DemoCorpusError(
                f"Stopped following after {timeout_seconds / 3600:.1f} h. The load is "
                f"still running on {target.ssh_host}; watch it with "
                f"`ssh {target.ssh_host} tail -f {log_path}`, or re-run this command "
                "once it exits to resume from the ledger."
            )
        sleep(poll_seconds)


def load_remote_corpus(
    target: RemoteTarget,
    *,
    slug: str,
    actor: str,
    remote_dir: str,
    corpus_host_dir: str = DEFAULT_CORPUS_HOST_DIR,
    corpus_name: str = FULL_CORPUS_NAME,
    runner: Callable[..., subprocess.CompletedProcess[bytes]] = subprocess.run,
    follow: Callable[..., int] = follow_remote_load,
    timeout_seconds: float = DEFAULT_LOAD_TIMEOUT_SECONDS,
) -> None:
    """Start the container-side load, then follow it to completion.

    Only ``remote_dir``'s basename reaches the container, under ``/corpus``;
    ``timeout_seconds`` bounds how long to follow before handing over the log.

    Raises:
        DemoCorpusError: If the load could not be started or exited non-zero.
    """
    manifest = f"{CONTAINER_CORPUS_DIR}/{Path(remote_dir).name}/manifest.jsonl"
    log_path = f"{corpus_host_dir.rstrip('/')}/load-{corpus_name}.log"
    probe = runner(remote_load_probe_command(target), check=False, capture_output=True)
    already_running = (probe.stdout or b"").decode("utf-8", "replace").strip() == "running"
    if already_running:
        print(f"A load is already running on {target.ssh_host}; following {log_path}.")
    else:
        print(f"Starting the container load on {target.ssh_host}; log: {log_path}")
        started = runner(
            remote_load_start_command(
                target,
                slug=slug,
                actor=actor,
                manifest=manifest,
                log_path=log_path,
            ),
            check=False,
        )
        if started.returncode != 0:
            raise DemoCorpusError(
                f"Could not start the container load (exit {started.returncode}). "
                "Nothing has been loaded."
            )
        print("Load started; following its log. Interrupting this does not stop it.")
    status = follow(target, log_path=log_path, runner=runner, timeout_seconds=timeout_seconds)
    if status != 0:
        raise DemoCorpusError(
            f"The container load exited {status}. Its output is above and in "
            f"{log_path} on {target.ssh_host}. The corpus_loads ledger is "
            "resumable: fix the cause and re-run this command."
        )


def seed_company_corpus(
    target: RemoteTarget,
    *,
    slug: str,
    actor: str,
    corpus_dir: Path,
    corpus_host_dir: str = DEFAULT_CORPUS_HOST_DIR,
    corpus_name: str = FULL_CORPUS_NAME,
    timeout_seconds: float = DEFAULT_LOAD_TIMEOUT_SECONDS,
) -> None:
    """Generate, copy, and load the company-history corpus end to end."""
    ensure_local_corpus(corpus_dir)
    remote_dir = push_corpus(
        corpus_dir,
        target,
        corpus_host_dir=corpus_host_dir,
        corpus_name=corpus_name,
    )
    load_remote_corpus(
        target,
        slug=slug,
        actor=actor,
        remote_dir=remote_dir,
        corpus_host_dir=corpus_host_dir,
        corpus_name=corpus_name,
        timeout_seconds=timeout_seconds,
    )


def _resolve_email(explicit: str | None) -> str:
    """Resolve the operator address from the flag, the environment, or a prompt.

    Raises:
        DemoCorpusError: If nothing supplies an address and there is no terminal.
    """
    for candidate in (explicit, os.getenv(EMAIL_ENV), os.getenv(BOOTSTRAP_EMAIL_ENV)):
        if candidate not in (None, ""):
            return candidate
    if not sys.stdin.isatty():
        raise DemoCorpusError(
            f"No operator email. Pass --email or set {EMAIL_ENV}; there is no "
            "terminal to prompt on."
        )
    return input("Administrator email: ")


def _resolve_password() -> str:
    """Read the password from ``DEMO_SEED_PASSWORD`` or prompt for it once.

    Raises:
        DemoCorpusError: If there is no terminal and no password in the
            environment.
    """
    from_environment = os.getenv(PASSWORD_ENV)
    if from_environment not in (None, ""):
        return from_environment
    if not sys.stdin.isatty():
        raise DemoCorpusError(
            f"No administrator password. Set {PASSWORD_ENV}; there is no terminal to prompt on."
        )
    return getpass.getpass("Administrator password: ")


@dataclass
class _Arguments:
    """Parsed command-line arguments, kept together for readability."""

    profile: str
    base_url: str
    email: str | None
    workspace_slug: str
    sample_data: Path
    skip_workspace: bool
    pace_seconds: float
    corpus_dir: Path
    corpus_host_dir: str
    actor: str
    load_timeout_seconds: float
    target: RemoteTarget = field(default_factory=RemoteTarget)


def _parse_args(argv: Sequence[str] | None) -> _Arguments:
    """Parse the operator-facing command line."""
    parser = argparse.ArgumentParser(
        description="Create the Demo Lab workspace and upload the synthetic demo corpus."
    )
    parser.add_argument(
        "--profile",
        choices=PROFILES,
        default=QA_PROFILE,
        help=(
            "qa uploads the ten curated v2 CSVs over HTTPS (default); "
            "company-full generates, copies, and loads the 1,000-run corpus"
        ),
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--email", help=f"Administrator address; also read from {EMAIL_ENV}")
    parser.add_argument("--workspace-slug", default=demo_workspace_slug())
    parser.add_argument("--sample-data", type=Path, default=default_sample_data_root())
    parser.add_argument(
        "--skip-workspace",
        action="store_true",
        help="Do not ssh; assume the workspace and membership already exist",
    )
    parser.add_argument("--pace-seconds", type=float, default=DEFAULT_PACE_SECONDS)
    parser.add_argument(
        "--corpus-dir",
        type=Path,
        default=None,
        help="company-full only: local corpus directory "
        f"(default generated-data/{FULL_CORPUS_NAME})",
    )
    parser.add_argument(
        "--corpus-host-dir",
        default=DEFAULT_CORPUS_HOST_DIR,
        help="company-full only: host side of the container's /corpus bind mount",
    )
    parser.add_argument(
        "--actor",
        default="seed_demo_corpus",
        help="company-full only: label recorded on every generated record",
    )
    parser.add_argument(
        "--load-timeout-hours",
        type=float,
        default=DEFAULT_LOAD_TIMEOUT_SECONDS / 3600,
        help="company-full only: how long to follow the detached load before handing "
        "back its log; the load itself is not stopped",
    )
    parser.add_argument("--ssh-host", default=DEFAULT_SSH_HOST)
    parser.add_argument("--deploy-dir", default=DEFAULT_DEPLOY_DIR)
    parser.add_argument("--compose", default=DEFAULT_COMPOSE)
    args = parser.parse_args(argv)
    return _Arguments(
        profile=args.profile,
        base_url=args.base_url,
        email=args.email,
        workspace_slug=args.workspace_slug,
        sample_data=args.sample_data,
        skip_workspace=args.skip_workspace,
        pace_seconds=args.pace_seconds,
        corpus_dir=args.corpus_dir or generated_corpus_dir(),
        corpus_host_dir=args.corpus_host_dir,
        actor=args.actor,
        load_timeout_seconds=args.load_timeout_hours * 3600,
        target=RemoteTarget(
            ssh_host=args.ssh_host,
            deploy_dir=args.deploy_dir,
            compose=args.compose,
        ),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Seed the demo corpus from the command line."""
    args = _parse_args(argv)
    if args.profile == COMPANY_FULL_PROFILE:
        try:
            if not args.skip_workspace:
                ensure_remote_workspace(
                    _resolve_email(args.email), args.workspace_slug, args.target
                )
            seed_company_corpus(
                args.target,
                slug=args.workspace_slug,
                actor=args.actor,
                corpus_dir=args.corpus_dir,
                corpus_host_dir=args.corpus_host_dir,
                timeout_seconds=args.load_timeout_seconds,
            )
        except DemoCorpusError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(f"Company-history corpus loaded into {args.workspace_slug}.")
        return 0

    try:
        paths = corpus_paths(args.sample_data)
        email = _resolve_email(args.email)
        password = _resolve_password()
        if not args.skip_workspace:
            ensure_remote_workspace(email, args.workspace_slug, args.target)

        api = DemoSeedApi(args.base_url, UrllibTransport())
        workspace_id = select_workspace(api.login(email, password), args.workspace_slug)
        print(f"Uploading {len(paths)} files into {args.workspace_slug} ({workspace_id}):")
        outcomes = seed_uploads(api, workspace_id, paths, pace_seconds=args.pace_seconds)
    except DemoCorpusError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    failures = [outcome for outcome in outcomes if not outcome.ok]
    if failures:
        print(f"{len(failures)} of {len(outcomes)} files failed.", file=sys.stderr)
        return 1
    print(f"Demo corpus ready: {len(outcomes)} runs in {args.workspace_slug}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
