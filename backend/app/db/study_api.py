"""Signed-in HTTP session and restart journal for the study adapter's authored commands."""

import json
import os
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import JsonValue

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.operator_session import operator_session
from app.db.seed_demo_corpus import select_workspace


class StudyApi:
    """Use one signed-in operator session and the server's workspace authorization boundary."""

    def __init__(self, base_url: str, credentials: dict[str, str], workspace_slug: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.pending_jobs = False
        self.session = operator_session(self.base_url, "fermplot-alpha-study-adapter/1")
        principal = self.request("POST", "/api/auth/login", body=credentials)
        self.principal_id = principal["id"]
        self.workspace_id = select_workspace(principal["workspaces"], workspace_slug)
        self.session.headers["X-Workspace-ID"] = self.workspace_id

    def request(
        self,
        method: str,
        path: str,
        *,
        body: JsonValue | dict[str, str] = None,
        headers: Mapping[str, str] | None = None,
    ) -> Any:
        """Return a successful JSON response or refuse with the server's bounded diagnostic."""
        deadline = time.monotonic() + 120
        delay = 1.0
        retried_read = False
        while True:
            response = self.session.request(
                method,
                self.base_url + path,
                json=body,
                headers=headers,
                timeout=60,
            )
            if time.monotonic() >= deadline:
                break
            if (
                method == "GET"
                and not retried_read
                and response.status_code == 503
                and response.headers.get("Retry-After") == "1"
            ):
                retried_read = True
                time.sleep(1)
                continue
            if response.status_code != 429:
                break
            if method != "GET" and (headers is None or "Idempotency-Key" not in headers):
                break
            time.sleep(delay)
            delay = min(delay * 2, 15.0)
        if not response.ok:
            raise RuntimeError(
                f"{method} {path}: HTTP {response.status_code}: {response.text[:2000]}"
            )
        return response.json() if response.content else None

    def page(self, path: str, key: str) -> list[dict[str, Any]]:
        """Read every bounded metadata page without fetching measurement observations."""
        rows = []
        joiner = "&" if "?" in path else "?"
        while True:
            page = self.request("GET", f"{path}{joiner}limit=200&offset={len(rows)}")
            rows.extend(page[key])
            if len(rows) >= page["total"]:
                return rows
            if not page[key]:
                raise RuntimeError(f"Incomplete pagination for {path}")

    def close(self) -> None:
        """Revoke the temporary operator session and release its local cookie jar."""
        try:
            # A durable job retains this session family; revoking it before terminal
            # publication would invalidate its initiating authority.
            if not self.pending_jobs:
                self.request("POST", "/api/auth/logout")
        finally:
            self.session.close()

    def wait_batch(self, experiment_id: str, batch_id: str, expected: int) -> list[dict[str, Any]]:
        """Wait for the batch while jobs finish, retaining the session if progress stalls."""
        deadline = time.monotonic() + 600
        finished = 0
        delay = 2
        while True:
            jobs = self.page(
                f"/api/experiments/{experiment_id}/response-jobs?batch_id={batch_id}", "jobs"
            )
            if len(jobs) != expected:
                raise RuntimeError("Response batch cardinality differs from the admitted selection")
            terminal = sum(job["state"] in {"succeeded", "failed", "cancelled"} for job in jobs)
            if terminal == expected:
                self.pending_jobs = False
                return jobs
            if terminal > finished:
                finished = terminal
                deadline = time.monotonic() + 600
            elif time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Response batch stalled at {finished}/{expected} for 600s; session retained"
                )
            time.sleep(delay)
            delay = min(delay * 2, 15)


def active_responses(api: StudyApi, study_path: str) -> list[dict[str, Any]]:
    """Read the active response definitions in a study."""
    return [
        row for row in api.page(study_path + "/responses", "responses") if row["retired_at"] is None
    ]


def active_scalar_responses(api: StudyApi, study_path: str) -> list[dict[str, Any]]:
    """Read the active definitions eligible for scalar demo evidence."""
    return [
        row
        for row in active_responses(api, study_path)
        if row["active_spec"]["spec"]["schema_version"] == 1
    ]


def preview_with_backoff(
    api: StudyApi, path: str, body: dict[str, JsonValue], *, budget_s: float = 120.0
) -> dict[str, JsonValue]:
    """Preview one response, retrying while earlier previews fill the principal's slots."""
    deadline = time.monotonic() + budget_s
    delay = 1.0
    while True:
        try:
            return api.request("POST", path + "/responses/preview", body=body)
        except RuntimeError as exc:
            if "preparation_concurrency_exceeded" not in str(exc) or time.monotonic() >= deadline:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 10.0)


class Journal:
    """Retain exact command bodies and preconditions so an interrupted invocation can replay."""

    def __init__(self, path: Path, identity: Mapping[str, JsonValue]) -> None:
        self.path = path
        self.data: dict[str, Any] = (
            json.loads(path.read_text()) if path.exists() else {"identity": identity, "steps": {}}
        )
        if self.data["identity"] != identity:
            raise ValueError("Journal belongs to a different deployment, workspace or plan")

    def save(self) -> None:
        """Atomically persist non-secret command receipts before advancing to the next step."""
        temporary = self.path.with_suffix(".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            json.dump(self.data, handle, indent=2)
        temporary.replace(self.path)

    def command(
        self,
        api: StudyApi,
        step: str,
        method: str,
        path: str,
        body: dict[str, JsonValue],
        experiment_id: str | None = None,
        idempotency_key: str | None = None,
        precondition: str | None = None,
        *,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        """Send or replay one unchanged authored command, preserving its original If-Match.

        ``experiment_id`` or ``run_id`` reads the target's current revision.
        ``precondition`` gives the If-Match directly.
        """
        saved: dict[str, Any] | None = self.data["steps"].get(step)
        if saved is None:
            headers = {
                "Idempotency-Key": idempotency_key
                or "alpha-study-" + canonical_digest([self.data["identity"], step], ASCII_COMPACT)
            }
            if experiment_id is not None:
                detail = api.request("GET", f"/api/experiments/{experiment_id}")
                headers["If-Match"] = f'"experiment:{experiment_id}:{detail["record_revision"]}"'
            if run_id is not None:
                detail = api.request("GET", f"/api/runs/{run_id}")
                headers["If-Match"] = f'"run:{run_id}:{detail["data_revision"]}"'
            if precondition is not None:
                headers["If-Match"] = precondition
            saved = {"method": method, "path": path, "body": body, "headers": headers}
            self.data["steps"][step] = saved
            self.save()
        if (saved["method"], saved["path"], saved["body"]) != (method, path, body):
            raise ValueError(f"Command changed on resume: {step}")
        if "receipt" not in saved:
            saved["receipt"] = api.request(method, path, body=body, headers=saved["headers"])
            self.save()
        return saved["receipt"]
