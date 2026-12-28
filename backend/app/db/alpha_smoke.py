"""Time what a demo visitor's first screens ask a deployment for, and fail on a slow one.

    python -m app.db.alpha_smoke --base-url http://127.0.0.1:8081 [--demo-readiness]

It signs in as the demo account through ``POST /api/auth/demo``, so the deployment
needs ``DEMO_USER_EMAIL``, the demo account, and the studies and lead overlay that the
demo opens (docs/ops/deploy-production.md#slot-rebuilds-and-first-deploy).

From a checkout, ``--demo-readiness`` also checks the lead board's evidence, its latest
report edition, automatic recompute, featured response counts and current productivity.

It exits 1 when a check fails, and 3 when the only failure is a stale pilot plan: the
deployment serves its screens, but refresh jobs and previews refuse until the plan is
registered and activated again.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, NoReturn, Protocol

import requests

from app.db.demo_readiness import demo_expectations
from app.db.operator_session import operator_session
from app.schemas.run_series import LIVE_SERIES_REPRESENTATION

USER_AGENT = "fermplot-alpha-smoke/1"
ARTIFACT_PAGE = 100
METRIC_PAGE = 200
STUDY_PAGE = 200
PILOT_PLAN_CHECK = "pilot plan current"
STALE_PLAN_EXIT = 3
STALE_PLAN = (
    "the active pilot registration is behind the catalogue epoch or the plan schema; refresh"
    " jobs and previews refuse until a plan is registered and activated again"
    " (docs/ops/scientific-readiness.md#pilot-plan-reactivation)"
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
    """One smoke check's verdict, elapsed time and optional diagnostic."""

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

    def run(self, *, demo_readiness: bool = False) -> list[CheckResult]:
        """Run every check, stopping at the first that leaves the rest without input."""
        try:
            self._run(demo_readiness=demo_readiness)
            if demo_readiness:
                self._demo_readiness()
        except SmokeFailed:
            pass
        return self.results

    def _run(self, *, demo_readiness: bool) -> None:
        self.call("GET /", "GET", "/")
        self.call("GET /api/auth/me signed out", "GET", "/api/auth/me", expect=401)
        availability = self.call("GET /api/auth/demo", "GET", "/api/auth/demo").json()
        if availability.get("available") is not True:
            self.refuse("demo available", f"answered {availability}")
        principal = self.call("POST /api/auth/demo", "POST", "/api/auth/demo").json()
        workspace_id = principal.get("example_workspace_id") or (
            principal.get("active_workspace") or {}
        ).get("id")
        if not workspace_id:
            self.refuse("demo workspace", "the demo principal has no example workspace")
        self.headers = {"X-Workspace-ID": workspace_id}
        status = self.call("GET /api/catalogue-status", "GET", "/api/catalogue-status").json()
        self._pilot_plan(status.get("pilot_plan"))
        if demo_readiness:
            self._system_recompute(status["recompute"])
        lead = self._lead_overlay()
        query = lead["query"]
        codes = self._metric_codes(query.get("metric_ids") or [])
        self.call(
            "POST /api/runs/compare",
            "POST",
            "/api/runs/compare",
            body={
                "series_representation": LIVE_SERIES_REPRESENTATION,
                "run_ids": query["run_ids"],
                "compatibility_mode": "warn",
                "quality": ["good", "suspect"],
                "alignment": "relative",
                "event_anchor_kind": "inoculation",
                **({"metrics": codes} if codes else {}),
            },
        )
        studies = self._studies_page(limit=1, offset=0)
        if not studies["experiments"]:
            self.refuse("study summary", "the demo workspace has no study")
        self._study_summary(studies["experiments"][0]["id"])

    def _studies_page(self, *, limit: int, offset: int) -> dict[str, Any]:
        return self.call(
            "GET /api/experiments",
            "GET",
            "/api/experiments",
            params={"limit": limit, "offset": offset},
        ).json()

    def _study_summary(self, study_id: str) -> Response:
        return self.call(
            "GET /api/experiments/{id}/summary",
            "GET",
            f"/api/experiments/{study_id}/summary",
            params={"limit": 50, "offset": 0},
        )

    def _demo_readiness(self) -> None:
        board_title, expected, productivity = demo_expectations()
        with suppress(SmokeFailed):
            self._check_demo_board(board_title)
        studies = self._demo_study_ids(set(expected) | productivity.keys())
        for study, (expected_count, labels) in expected.items():
            with suppress(SmokeFailed):
                counts = self._eligible_counts(studies.get(study), labels)
                for label in labels:
                    count = counts.get(label, 0)
                    self.results.append(
                        CheckResult(
                            f"response {study} / {label}",
                            0.0,
                            count >= expected_count,
                            f"{count} eligible runs, expected {expected_count}",
                        )
                    )
        for study, (label, expected_count) in productivity.items():
            with suppress(SmokeFailed):
                self._check_productivity(study, studies.get(study), label, expected_count)

    def _check_productivity(
        self, study: str, study_id: str | None, label: str, expected: int
    ) -> None:
        count = self._productivity_count(study_id, label) if study_id is not None else 0
        self.results.append(
            CheckResult(
                f"productivity {study}",
                0.0,
                count == expected,
                f"{count} current cells in g/(L·h), expected {expected}",
            )
        )

    def _productivity_count(self, study_id: str, label: str) -> int:
        path = f"/api/experiments/{study_id}"
        response_id = self._active_response_ids(study_id).get(label)
        if response_id is None:
            return 0
        matrix = self.call(
            "GET /api/experiments/{id}/matrix",
            "GET",
            path + "/matrix",
            params={"limit": 200, "response_ids": response_id},
        ).json()
        return sum(
            cell["freshness"] == "current"
            and (result := cell["scalar"]) is not None
            and result["outcome"] == "value"
            and result["value"] is not None
            and result["unit"] == "g/(L·h)"
            for row in matrix["rows"]
            if row["membership"] == "home"
            for cell in row["cells"]
            if cell["response_id"] == response_id
        )

    def _demo_board_id(self, title: str) -> str:
        params: dict[str, Any] = {"state": "active", "limit": 100}
        while True:
            page = self.call("GET /api/boards", "GET", "/api/boards", params=params).json()
            for board in page["items"]:
                if board["title"] == title:
                    return board["id"]
            cursor = page["next_cursor"]
            if cursor is None:
                self.refuse(f"board {title}", "no active lead board")
            params = {**params, "cursor": cursor}

    def _check_demo_board(self, title: str) -> None:
        board_id = self._demo_board_id(title)
        detail = self.call("GET /api/boards/{id}", "GET", f"/api/boards/{board_id}").json()
        for item in detail["items"]:
            older_citations = [
                f"older citation: {citation['evidence_item_key']}"
                for citation in item["citations"]
                if citation["state"] != "current"
            ]
            self._check_current(
                f"artifact {item['title']}",
                item["freshness"],
                {"data_state": "fresh", "definition_state": "current", "render_state": "supported"},
                older_citations,
            )
        editions = self.call(
            "GET /api/report-publications",
            "GET",
            "/api/report-publications",
            params={"board_id": board_id, "limit": 1},
        ).json()["items"]
        if not editions:
            self.refuse(f"report {title}", "no published edition")
        edition = editions[0]
        board_revision = detail["board"]["record_revision"]
        published_revision = edition["board_revision"]
        problems = []
        if published_revision != board_revision:
            problems.append(
                f"published board revision {published_revision} differs from current revision "
                f"{board_revision}"
            )
        self._check_current(
            f"report {edition['title']} (edition {edition['edition_number']})",
            edition["source_status"],
            dict.fromkeys(("source_state", "definition_state", "evidence_state"), "current"),
            problems,
        )

    def _check_current(
        self,
        name: str,
        status: dict[str, Any],
        expected: dict[str, str],
        other_problems: list[str] | None = None,
    ) -> None:
        problems = [
            f"{field}={status[field]}"
            for field, value in expected.items()
            if status[field] != value
        ]
        detail = ", ".join(problems)
        if problems and status["reasons"]:
            detail += f" ({', '.join(status['reasons'])})"
        details = ([detail] if detail else []) + (other_problems or [])
        self.results.append(CheckResult(name, 0.0, not details, ", ".join(details)))

    def _demo_study_ids(self, wanted: set[str]) -> dict[str, str]:
        studies: dict[str, str] = {}
        offset = 0
        while True:
            page = self._studies_page(limit=STUDY_PAGE, offset=offset)
            for row in page["experiments"]:
                if row["status"] != "archived" and row["name"] in wanted:
                    studies.setdefault(row["name"], row["id"])
            offset += len(page["experiments"])
            if studies.keys() == wanted or offset >= page["total"] or not page["experiments"]:
                return studies

    def _active_response_ids(self, study_id: str) -> dict[str, str]:
        definitions = self.call(
            "GET /api/experiments/{id}/responses",
            "GET",
            f"/api/experiments/{study_id}/responses",
        ).json()["responses"]
        return {row["label"]: row["id"] for row in definitions if row["retired_at"] is None}

    def _eligible_counts(self, study_id: str | None, labels: list[str]) -> dict[str, int]:
        if study_id is None:
            return {}
        ids = self._active_response_ids(study_id)
        selected = [ids[label] for label in labels if label in ids]
        if not selected:
            return {}
        summary = self.call(
            "GET /api/experiments/{id}/summary",
            "GET",
            f"/api/experiments/{study_id}/summary",
            params={"limit": 50, "offset": 0, "response_ids": selected},
        ).json()
        return {
            entry["response"]["label"]: entry["eligible_count"] for entry in summary["responses"]
        }

    def _pilot_plan(self, state: str | None) -> None:
        if state == "stale":
            self.results.append(CheckResult(PILOT_PLAN_CHECK, 0.0, False, STALE_PLAN))
        elif state in PLAN_STATES:
            self.results.append(CheckResult(PILOT_PLAN_CHECK, 0.0, True, PLAN_STATES[state]))
        else:
            self.refuse("pilot plan state", f"answered pilot_plan={state!r}")

    def _system_recompute(self, recompute: dict[str, object]) -> None:
        state = recompute["status"]
        detail = (
            f"{state}, {recompute['pending_experiments']} pending experiments, "
            f"{recompute['pending_cells']} pending cells, {recompute['failed_cells']} failed cells"
        )
        if recompute["blocked_reason"]:
            detail += f" ({recompute['blocked_reason']})"
        self.results.append(CheckResult("system recompute", 0.0, state == "settled", detail))

    def _lead_overlay(self) -> dict[str, Any]:
        oldest: dict[str, str] | None = None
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
                    **({"cursor": cursor} if cursor is not None else {}),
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
    parser.add_argument(
        "--demo-readiness",
        action="store_true",
        help="Also check the lead board, latest report edition and featured response counts.",
    )
    args = parser.parse_args(argv)
    session = operator_session(args.base_url, USER_AGENT)
    results = Smoke(session, args.base_url, args.max_seconds).run(
        demo_readiness=args.demo_readiness
    )
    return report(results, args.base_url)


if __name__ == "__main__":
    sys.exit(main())
