"""Time what a demo visitor's first screens ask a deployment for, and fail on a slow one.

    python -m app.db.alpha_smoke --base-url http://127.0.0.1:8081 [--max-seconds 5]

It signs in as the demo account through ``POST /api/auth/demo``, so the deployment
needs ``DEMO_USER_EMAIL``, the demo account, and the studies and lead overlay that the
demo opens (docs/ops/empty-database-bootstrap.md).

It exits 1 when a check fails, and 3 when the only failure is a stale pilot plan: the
deployment serves its screens, but refresh jobs and previews refuse until the plan is
registered and activated again.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NoReturn, Protocol

import requests

from app.db.operator_session import operator_session

USER_AGENT = "fermplot-alpha-smoke/1"
ARTIFACT_PAGE = 100
METRIC_PAGE = 200
SERIES_REPRESENTATION = "acquisition-v1"
PILOT_PLAN_CHECK = "pilot plan current"
STALE_PLAN_EXIT = 3
STALE_PLAN = (
    "the active pilot registration is behind the catalogue epoch or the plan schema; refresh"
    " jobs and previews refuse until a plan is registered and activated again"
    ' (docs/ops/empty-database-bootstrap.md, "Pilot plan and rate results")'
)
PLAN_STATES = {"current": "", "none": "no active plan", None: "not reported by this deployment"}


class Response(Protocol):
    """The part of a ``requests.Response`` the check reads."""

    status_code: int

    def json(self) -> Any:
        """Return the decoded body."""
        ...


class Transport(Protocol):
    """The part of a ``requests.Session`` the check uses."""

    def request(
        self,
        method: str,
        url: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> Response:
        """Send one request."""
        ...


@dataclass(frozen=True)
class CheckResult:
    """One timed request and whether it met its status and time bound."""

    name: str
    seconds: float
    ok: bool
    detail: str = ""

    def line(self) -> str:
        """Return the result as one printable line."""
        verdict = "ok  " if self.ok else "FAIL"
        suffix = f"  {self.detail}" if self.detail else ""
        return f"{verdict} {self.seconds:6.2f}s  {self.name}{suffix}"


class SmokeFailed(Exception):
    """A request answered with the wrong status, so the checks that need it cannot run."""


class Smoke:
    """Run the checks in order against one deployment and keep each result."""

    def __init__(
        self,
        transport: Transport,
        base_url: str,
        max_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.transport = transport
        self.base_url = base_url.rstrip("/")
        self.max_seconds = max_seconds
        self.clock = clock
        self.results: list[CheckResult] = []
        self.headers: dict[str, str] = {}

    def call(
        self,
        name: str,
        method: str,
        path: str,
        *,
        expect: int = 200,
        body: Any = None,
        params: dict[str, Any] | None = None,
    ) -> Response:
        """Send one timed request and return its response when the status is ``expect``.

        Raises:
            SmokeFailed: The request failed or the status is not ``expect``.
        """
        started = self.clock()
        try:
            response = self.transport.request(
                method,
                self.base_url + path,
                json=body,
                params=params,
                headers=self.headers,
                timeout=max(self.max_seconds * 4, 30),
            )
        except requests.RequestException as exc:
            self.results.append(CheckResult(name, self.clock() - started, False, str(exc)))
            raise SmokeFailed(name) from exc
        seconds = self.clock() - started
        if response.status_code != expect:
            self.results.append(
                CheckResult(name, seconds, False, f"HTTP {response.status_code}, expected {expect}")
            )
            raise SmokeFailed(name)
        slow = seconds > self.max_seconds
        self.results.append(
            CheckResult(name, seconds, not slow, f"over {self.max_seconds:g}s" if slow else "")
        )
        return response

    def refuse(self, name: str, detail: str) -> NoReturn:
        """Record a check that could not run because the deployment lacks what it needs.

        Raises:
            SmokeFailed: Always.
        """
        self.results.append(CheckResult(name, 0.0, False, detail))
        raise SmokeFailed(name)

    def run(self) -> list[CheckResult]:
        """Run every check, stopping at the first that leaves the rest without input."""
        try:
            self._run()
        except SmokeFailed:
            pass
        return self.results

    def _run(self) -> None:
        self.call("GET /", "GET", "/")
        self.call("GET /api/auth/me signed out", "GET", "/api/auth/me", expect=401)
        availability = self.call("GET /api/auth/demo", "GET", "/api/auth/demo").json()
        if availability.get("available") is not True:
            self.refuse("demo available", f"answered {availability}")
        principal = self.call("POST /api/auth/demo", "POST", "/api/auth/demo").json()
        workspace = principal.get("active_workspace") or {}
        if not workspace.get("id"):
            self.refuse("demo workspace", "the demo principal has no active workspace")
        self.headers = {"X-Workspace-ID": workspace["id"]}
        status = self.call("GET /api/catalogue-status", "GET", "/api/catalogue-status").json()
        self._pilot_plan(status.get("pilot_plan"))
        lead = self._lead_overlay()
        query = lead["query"]
        codes = self._metric_codes(query.get("metric_ids") or [])
        self.call(
            "POST /api/runs/compare",
            "POST",
            "/api/runs/compare",
            body={
                "series_representation": SERIES_REPRESENTATION,
                "run_ids": query["run_ids"],
                "compatibility_mode": "warn",
                "quality": ["good", "suspect"],
                "alignment": "relative",
                "event_anchor": "inoculation",
                **({"metrics": codes} if codes else {}),
            },
        )
        studies = self.call(
            "GET /api/experiments", "GET", "/api/experiments", params={"limit": 1, "offset": 0}
        ).json()
        if not studies["experiments"]:
            self.refuse("study summary", "the demo workspace has no study")
        study_id = studies["experiments"][0]["id"]
        self.call(
            "GET /api/experiments/{id}/summary",
            "GET",
            f"/api/experiments/{study_id}/summary",
            params={"limit": 50, "offset": 0},
        )

    def _pilot_plan(self, state: str | None) -> None:
        if state == "stale":
            self.results.append(CheckResult(PILOT_PLAN_CHECK, 0.0, False, STALE_PLAN))
        elif state in PLAN_STATES:
            self.results.append(CheckResult(PILOT_PLAN_CHECK, 0.0, True, PLAN_STATES[state]))
        else:
            self.refuse("pilot plan state", f"answered pilot_plan={state!r}")

    def _lead_overlay(self) -> dict:
        oldest: dict | None = None
        cursor: str | None = None
        while True:
            page = self.call(
                "GET /api/artifacts timeseries",
                "GET",
                "/api/artifacts",
                params={
                    "kind": "timeseries:v1",
                    "state": "active",
                    "limit": ARTIFACT_PAGE,
                    **({"cursor": cursor} if cursor else {}),
                },
            ).json()
            for artifact in page["items"]:
                if oldest is None or artifact["created_at"] < oldest["created_at"]:
                    oldest = artifact
            cursor = page.get("next_cursor")
            if not cursor:
                break
        if oldest is None:
            self.refuse("lead overlay", "the demo workspace has no timeseries artifact")
        detail = self.call(
            "GET /api/artifacts/{id}", "GET", f"/api/artifacts/{oldest['id']}"
        ).json()
        spec = (detail.get("head_version") or {}).get("spec") or {}
        if spec.get("kind") != "timeseries:v1" or len(spec["query"]["run_ids"]) < 2:
            self.refuse("lead overlay", "the oldest overlay has no comparable runs")
        return spec

    def _metric_codes(self, metric_ids: list[str]) -> list[str]:
        wanted = set(metric_ids)
        codes: dict[str, str] = {}
        offset = 0
        while len(codes) < len(wanted):
            page = self.call(
                "GET /api/metrics",
                "GET",
                "/api/metrics",
                params={"include_inactive": "true", "limit": METRIC_PAGE, "offset": offset},
            ).json()
            codes.update(
                {
                    metric["id"]: metric["code"]
                    for metric in page["metrics"]
                    if metric["id"] in wanted
                }
            )
            if len(page["metrics"]) < METRIC_PAGE:
                break
            offset += METRIC_PAGE
        return [codes[metric_id] for metric_id in metric_ids if metric_id in codes]


def report(results: list[CheckResult], base_url: str) -> int:
    """Print one line per check and return the exit status.

    It is 0 when every check passed, ``STALE_PLAN_EXIT`` when the pilot plan check alone
    failed, and 1 otherwise.
    """
    for result in results:
        print(result.line())
    failed = [result for result in results if not result.ok]
    print(f"{len(results) - len(failed)} of {len(results)} checks passed against {base_url}")
    if not failed:
        return 0
    if all(result.name == PILOT_PLAN_CHECK for result in failed):
        return STALE_PLAN_EXIT
    return 1


def main(argv: list[str] | None = None) -> int:
    """Run the checks against ``--base-url`` and return the exit status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--max-seconds", type=float, default=5.0)
    args = parser.parse_args(argv)
    session = operator_session(args.base_url, USER_AGENT)
    return report(Smoke(session, args.base_url, args.max_seconds).run(), args.base_url)


if __name__ == "__main__":
    sys.exit(main())
