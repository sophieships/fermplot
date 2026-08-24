"""Seed the ``Demo Lab`` workspace with the synthetic demo corpus.

Run this from a checkout on the operator's machine, straight after
``bootstrap_admin``. It is one command that does two things, because neither
half can do the other's job:

* The workspace row and the membership are written **in the container**, over
  ``ssh`` — there is no workspace-create endpoint, so ``app.db.ensure_demo_workspace``
  writes them directly.
* The ten CSVs are uploaded **over HTTPS** to the public deployment, through the
  real ``POST /api/upload`` pipeline, so parsing, ingestion, and provenance run
  exactly as they do for a signed-in user.

The uploads run from here rather than from inside the container because
``sample-data/`` is deliberately excluded from the production image
(``backend/.dockerignore``); the files exist only in a checkout. Everything the
uploader needs is in the standard library, so no dependency is added for it.

Usage — one invocation, prompts for the bootstrap administrator's credentials::

    cd backend && uv run python -m app.db.seed_demo_corpus

Useful flags: ``--base-url`` (default ``https://beta.fermplot.com``),
``--ssh-host`` / ``--deploy-dir`` / ``--compose`` for the container hop, and
``--skip-workspace`` when the workspace already exists and only the uploads
need re-running. Re-running the whole command is safe: the workspace is
adopted rather than recreated, and files whose run is already present are
skipped.

Profiles
--------

``--profile qa`` (the default) is everything above: ten curated v2 CSVs pushed
over HTTPS.

``--profile company-full`` seeds the 1,000-run company-history corpus instead,
and takes a different route because that corpus is ~70 MB and 6.2 M
measurements — far more than the upload endpoint's rate limit should ever see.
It:

1. generates ``backend/generated-data/company_history_1k/`` here if it is
   missing (``scripts.synth_data`` only exists in a checkout, never in the
   image), refusing to write anywhere git does not ignore;
2. ``rsync``s it to ``<ssh-host>:/srv/fermplot/corpus/company_history_1k/``,
   which ``docker-compose.prod.yml`` bind-mounts read-only at ``/corpus``;
3. starts ``python -m app.db.load_demo_corpus`` **detached** in the backend
   container, writing to a log on the host, and tails that log until it exits.

Step 3 takes hours, so it deliberately outlives the ``ssh`` session: if this
command is interrupted the load keeps going, and re-running it either follows
the running load's log or resumes from the ``corpus_loads`` ledger. Two
prerequisites are the container's to enforce, and it names both: the workspace
must exist and be active, and the global metric catalog must be seeded.
"""

from __future__ import annotations

import argparse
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
from http.cookiejar import CookieJar
from pathlib import Path
from typing import Any, Protocol

from app.db.ensure_demo_workspace import DEMO_WORKSPACE_SLUG

DEFAULT_BASE_URL = "https://beta.fermplot.com"
DEFAULT_SSH_HOST = "fermPlot_11.29.23"
DEFAULT_DEPLOY_DIR = "/srv/fermplot/deploy"
DEFAULT_COMPOSE = (
    "docker compose --env-file .env.prod "
    "-f docker-compose.base.yml -f docker-compose.prod.yml"
)
EMAIL_ENV = "DEMO_SEED_EMAIL"
BOOTSTRAP_EMAIL_ENV = "BOOTSTRAP_ADMIN_EMAIL"
# Only an explicit DEMO_SEED_PASSWORD is honoured. Falling back to
# BOOTSTRAP_ADMIN_PASSWORD would let a shell variable left over from the
# bootstrap step sign in without the operator noticing which account was used.
PASSWORD_ENV = "DEMO_SEED_PASSWORD"

# Relative to ``backend/sample-data/v2``. All synthetic; the sibling
# ``.truth.json`` fixtures are analysis expectations, not uploads.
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

# RATE_LIMIT_UPLOAD defaults to 5/minute, so ten files cannot go straight
# through. Pacing keeps the run under the budget; the 429 handler is what makes
# it correct when the deployment configures a tighter one.
DEFAULT_PACE_SECONDS = 13.0
DEFAULT_RETRY_AFTER_SECONDS = 60.0
MAX_RATE_LIMIT_RETRIES = 4
RUN_PAGE_LIMIT = 200

QA_PROFILE = "qa"
COMPANY_FULL_PROFILE = "company-full"
PROFILES = (QA_PROFILE, COMPANY_FULL_PROFILE)
# The one generated corpus this command knows how to ship. Named here rather
# than taken from a flag so the host path, the container path, and the log file
# cannot drift apart.
FULL_CORPUS_NAME = "company_history_1k"
# Host side of docker-compose.prod.yml's `/corpus:ro` bind.
DEFAULT_CORPUS_HOST_DIR = "/srv/fermplot/corpus"
CONTAINER_CORPUS_DIR = "/corpus"
# macOS ships openrsync, which trips over some trees; Homebrew's is the one to
# use when it is installed. Both are called the same way.
HOMEBREW_RSYNC = Path("/opt/homebrew/bin/rsync")
# The load is detached on the host, so these bound how long this command follows
# it - not how long it may take. Interrupting the tail never stops the load.
# 1,000 runs measured ~2.5 h on an M-series Mac; a t4g.medium is slower, so the
# follow window is generous rather than a guess at the real duration.
DEFAULT_LOAD_POLL_SECONDS = 20.0
DEFAULT_LOAD_TIMEOUT_SECONDS = 12 * 60 * 60
# Emitted by the poll command after the log lines, so one round trip returns
# both the new output and whether the load has finished.
STATUS_MARKER = "__fermplot_load_status__"


class DemoCorpusError(RuntimeError):
    """Raised when the demo corpus cannot be seeded."""


@dataclass(frozen=True)
class Response:
    """One HTTP response, decoupled from the transport that produced it.

    Attributes:
        status: HTTP status code, including error statuses.
        headers: Response headers, looked up case-insensitively by ``header``.
        body: Raw response body.
    """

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
            DemoCorpusError: If the body is not JSON, which in practice means a
                proxy answered instead of the API.
        """
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DemoCorpusError(f"Expected JSON from the API, got {self.body[:200]!r}") from exc

    def detail(self) -> str:
        """Return a short, printable description of a failure response."""
        try:
            payload = json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return self.body[:200].decode("utf-8", "replace")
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


USER_AGENT = "fermplot-seed-demo-corpus/1 (+https://github.com/sophieships/fermplot-redesign)"


class UrllibTransport:
    """Standard-library transport with a cookie jar for the session cookies.

    ``POST /api/auth/login`` answers with httpOnly cookies and no token in the
    body, so the jar *is* the credential store. It is never printed and never
    leaves this process.
    """

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            urllib.request.HTTPCookieProcessor(CookieJar()),
        )
        # Cloudflare's Browser Integrity Check fronts beta.fermplot.com and
        # rejects urllib's default ``Python-urllib/x.y`` agent outright with a
        # 403 ("blocked access based on your browser's signature") before the
        # request reaches the origin. A descriptive agent passes, and names the
        # tool in the access log.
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

    Args:
        filename: Name the server records for the upload; it becomes the run name.
        content: Raw file bytes.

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
    """Return how long a 429 asked the client to wait.

    Only the delta-seconds form is read; an HTTP-date ``Retry-After`` falls back
    to the default rather than being misread as a tiny delay.
    """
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
        DemoCorpusError: If any file is missing, naming all of them at once so
            a wrong ``--sample-data`` is one error rather than ten.
    """
    paths = [sample_data_root / name for name in names]
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise DemoCorpusError(
            "Missing corpus files:\n  " + "\n  ".join(missing) +
            "\nPass --sample-data pointing at backend/sample-data/v2 in a checkout."
        )
    return paths


def default_sample_data_root() -> Path:
    """Return ``backend/sample-data/v2`` as seen from this module's checkout."""
    return Path(__file__).resolve().parents[2] / "sample-data" / "v2"


class DemoSeedApi:
    """The three API calls the seeder makes, against one deployment."""

    def __init__(self, base_url: str, transport: Transport):
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    def _url(self, path: str) -> str:
        return f"{self._base_url}{path}"

    def login(self, email: str, password: str) -> list[dict[str, Any]]:
        """Sign in and return the workspaces the account can reach.

        No ``Origin`` header is sent, which is what makes this an API client
        rather than a browsing context to the CSRF check on the auth routes.

        Returns:
            The ``workspaces`` list from the principal payload.

        Raises:
            DemoCorpusError: If sign-in was refused. The submitted password is
                never included in the message.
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

    def run_names(self, workspace_id: str) -> set[str]:
        """Return the names of the runs already in a workspace.

        A run created by upload is named after the file's stem, so this is how
        a re-run tells an already-seeded file from a new one.

        Raises:
            DemoCorpusError: If the listing was refused.
        """
        response = self._transport.send(
            "GET",
            self._url(f"/api/runs?limit={RUN_PAGE_LIMIT}&offset=0"),
            headers={"Accept": "application/json", "X-Workspace-ID": workspace_id},
            body=None,
        )
        if response.status != 200:
            raise DemoCorpusError(
                f"Listing runs failed with HTTP {response.status}: {response.detail()}"
            )
        return {run["name"] for run in response.json().get("runs", [])}

    def upload(self, workspace_id: str, path: Path) -> Response:
        """Upload one CSV into a workspace through the public upload endpoint."""
        content_type, body = encode_multipart(path.name, path.read_bytes())
        return self._transport.send(
            "POST",
            self._url("/api/upload"),
            headers={
                "Accept": "application/json",
                "Content-Type": content_type,
                "X-Workspace-ID": workspace_id,
            },
            body=body,
        )


def select_workspace(workspaces: Iterable[Mapping[str, Any]], slug: str) -> str:
    """Return the ID of the workspace with a given slug.

    Raises:
        DemoCorpusError: If the account cannot reach that workspace, which means
            the container-side step did not run or granted a different account.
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
    """What happened to one corpus file.

    Attributes:
        name: The run name the file seeds, i.e. its stem.
        state: One of ``uploaded``, ``duplicate``, ``present``, ``failed``.
        detail: A short printable note; empty when there is nothing to add.
    """

    name: str
    state: str
    detail: str = ""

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
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        response = api.upload(workspace_id, path)
        if response.status == 429:
            if attempt == MAX_RATE_LIMIT_RETRIES:
                return UploadOutcome(name, "failed", "rate limited after repeated retries")
            wait = retry_after_seconds(response)
            print(f"  {name:<34} rate limited; waiting {wait:.0f}s")
            sleep(wait)
            continue
        if response.status not in (200, 201):
            return UploadOutcome(name, "failed", f"HTTP {response.status}: {response.detail()}")
        payload = response.json()
        # A duplicate short-circuit is a 200 with is_duplicate set and no
        # file_id: the run is already seeded, which is the outcome we want.
        state = "duplicate" if payload.get("is_duplicate") else "uploaded"
        return UploadOutcome(name, state, f"run_id={payload.get('run_id')}")
    raise AssertionError("unreachable: the retry loop always returns")


def seed_uploads(
    api: DemoSeedApi,
    workspace_id: str,
    paths: Sequence[Path],
    *,
    sleep: Callable[[float], None] = time.sleep,
    pace_seconds: float = DEFAULT_PACE_SECONDS,
) -> list[UploadOutcome]:
    """Upload every corpus file that is not already a run in the workspace.

    Args:
        api: The signed-in API client.
        workspace_id: The demo workspace to upload into.
        paths: Corpus files, in the order they should appear.
        sleep: Injected for tests; the real one is ``time.sleep``.
        pace_seconds: Delay between uploads, to stay inside the upload budget.

    Returns:
        One outcome per file, in the same order.
    """
    existing = api.run_names(workspace_id)
    outcomes: list[UploadOutcome] = []
    uploaded_any = False
    for path in paths:
        if path.stem in existing:
            outcomes.append(UploadOutcome(path.stem, "present", "already seeded"))
            continue
        if uploaded_any and pace_seconds > 0:
            sleep(pace_seconds)
        outcome = _upload_with_retry(api, workspace_id, path, sleep=sleep)
        uploaded_any = True
        outcomes.append(outcome)
    for outcome in outcomes:
        print(outcome.line())
    return outcomes


@dataclass(frozen=True)
class RemoteTarget:
    """Where the container-side step runs.

    Attributes:
        ssh_host: SSH destination or alias for the deployment host.
        deploy_dir: Directory on that host holding the compose files.
        compose: The compose invocation, used verbatim on the remote shell.
    """

    ssh_host: str = DEFAULT_SSH_HOST
    deploy_dir: str = DEFAULT_DEPLOY_DIR
    compose: str = DEFAULT_COMPOSE


def remote_workspace_command(email: str, slug: str, target: RemoteTarget) -> list[str]:
    """Build the ``ssh`` argv that creates the workspace inside the container.

    ``compose`` is inserted verbatim because it is an operator-supplied command
    line; the values that come from the run — the directory, the address, the
    slug — are quoted.
    """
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
        DemoCorpusError: If ``ssh`` or the remote command failed. The remote
            command prints its own diagnosis, so nothing is re-wrapped here.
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
    """Generate the company-history corpus here if it is not already generated.

    The generator lives under ``backend/scripts``, which the production image
    excludes, so this only ever works from a checkout — which is exactly where
    this command runs. Generation is deterministic, so an existing directory
    with a manifest is left alone.

    Args:
        corpus_dir: Where the corpus lives, normally ``generated_corpus_dir()``.

    Returns:
        The corpus manifest path.

    Raises:
        DemoCorpusError: If the generator is not importable, or it refuses to
            write because the output path is not ignored by git.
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
        # Guards the directory actually being written, so --corpus-dir cannot
        # drop 70 MB of generated CSVs into a tracked path.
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
    """Build the argv that copies a corpus directory onto the deploy host.

    ``rsync`` is preferred because a re-run then transfers only what changed;
    ``scp -r`` is the fallback for a machine without it and re-sends everything.
    The trailing slash on the source is what puts the *contents* under
    ``remote_dir`` rather than nesting another directory inside it.
    """
    destination = f"{target.ssh_host}:{remote_dir}/"
    if rsync.is_file():
        return [str(rsync), "-az", "--delete", f"{corpus_dir}/", destination]
    if shutil.which("rsync"):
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
    """Create the remote corpus directory and copy the corpus into it.

    Args:
        corpus_dir: The local corpus directory, manifest included.
        target: Where to copy it.
        corpus_host_dir: Host side of the container's ``/corpus`` bind mount.
        corpus_name: Directory name under it.
        runner: Injected for tests; the real one is ``subprocess.run``.

    Returns:
        The remote directory the corpus now lives in.

    Raises:
        DemoCorpusError: If the directory could not be created — most often
            because it is root-owned, which the runbook's ``chown`` step is for
            — or the copy failed.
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
            f"{made.returncode}). It is probably root-owned; see the demo-corpus "
            "step in docs/ops/deploy-production.md."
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
    """Build the ``ssh`` argv that starts the container load and returns at once.

    The load runs for hours, so it is put in its own session with ``setsid``:
    the ``ssh`` connection dropping, or this command being interrupted, must not
    kill it. Its exit status lands in a sibling ``.status`` file, which is how
    the poller tells "still running" from "finished".
    """
    inner = (
        f"{target.compose} exec -T backend python -m app.db.load_demo_corpus "
        f"--manifest {shlex.quote(manifest)} --workspace {shlex.quote(slug)} "
        f"--actor {shlex.quote(actor)}"
    )
    status_path = f"{log_path}.status"
    detached = shlex.quote(f"{inner}; echo $? > {shlex.quote(status_path)}")
    # The `{ ... & }` group is what keeps `&&` binding to the whole chain: an
    # unbraced trailing `&` would background `cd && rm && setsid` together and
    # this command would report success even when the deploy directory is gone.
    remote = (
        f"cd {shlex.quote(target.deploy_dir)} && "
        f"rm -f {shlex.quote(log_path)} {shlex.quote(status_path)} && "
        f"{{ setsid nohup sh -c {detached} </dev/null "
        f">{shlex.quote(log_path)} 2>&1 & }} && echo started"
    )
    return ["ssh", target.ssh_host, remote]


def remote_load_probe_command(target: RemoteTarget) -> list[str]:
    """Build the ``ssh`` argv that reports whether a load is already running.

    Two concurrent loads would serialize on the workspace advisory lock rather
    than corrupt anything, but the second would sit there looking hung, so this
    command follows the running one instead of starting a rival.
    """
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
        except ValueError:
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

    Args:
        target: The deploy host.
        log_path: The log the detached load writes to.
        runner: Injected for tests; the real one is ``subprocess.run``.
        sleep: Injected for tests.
        clock: Injected for tests; monotonic seconds.
        poll_seconds: Delay between polls.
        timeout_seconds: How long to *follow*, not how long the load may take.

    Returns:
        The load's exit status.

    Raises:
        DemoCorpusError: If following timed out. The load is still running on
            the host; the message says how to watch or resume it.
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

    Args:
        target: The deploy host.
        slug: Workspace to load into.
        actor: Label recorded on every generated record.
        remote_dir: Host directory the corpus was copied to; only its basename
            reaches the container, under ``/corpus``.
        corpus_host_dir: Host side of the ``/corpus`` bind, used to place the log.
        corpus_name: Corpus directory name, used to name the log.
        runner: Injected for tests.
        follow: Injected for tests; tails the log.
        timeout_seconds: How long to follow before handing the operator the log.

    Raises:
        DemoCorpusError: If the load could not be started, or it exited
            non-zero. The ledger is resumable either way.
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
        if candidate:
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
    if from_environment:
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
    parser.add_argument("--workspace-slug", default=DEMO_WORKSPACE_SLUG)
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
            # No password: this profile never signs in to the API, so asking for
            # one would be a prompt with nothing behind it.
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
