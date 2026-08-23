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
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shlex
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

    base_url: str
    email: str | None
    workspace_slug: str
    sample_data: Path
    skip_workspace: bool
    pace_seconds: float
    target: RemoteTarget = field(default_factory=RemoteTarget)


def _parse_args(argv: Sequence[str] | None) -> _Arguments:
    """Parse the operator-facing command line."""
    parser = argparse.ArgumentParser(
        description="Create the Demo Lab workspace and upload the synthetic demo corpus."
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
    parser.add_argument("--ssh-host", default=DEFAULT_SSH_HOST)
    parser.add_argument("--deploy-dir", default=DEFAULT_DEPLOY_DIR)
    parser.add_argument("--compose", default=DEFAULT_COMPOSE)
    args = parser.parse_args(argv)
    return _Arguments(
        base_url=args.base_url,
        email=args.email,
        workspace_slug=args.workspace_slug,
        sample_data=args.sample_data,
        skip_workspace=args.skip_workspace,
        pace_seconds=args.pace_seconds,
        target=RemoteTarget(
            ssh_host=args.ssh_host,
            deploy_dir=args.deploy_dir,
            compose=args.compose,
        ),
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Seed the demo corpus from the command line."""
    args = _parse_args(argv)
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
