"""Arrange the alpha synthetic fixtures into studies through authenticated authoring commands."""

import argparse
import json
import os
import time
from collections import defaultdict
from pathlib import Path

import requests

from app.db.corpus.fingerprint import sha256_json
from app.db.corpus.loader import read_manifest
from app.db.seed_demo_corpus import select_workspace
from app.schemas.experiment_responses import ResponseBatch
from app.schemas.experiments import ExperimentCreate

QA_NAMES = (
    "run_1004_temp_warmup",
    "run_1005_negative_glucose",
    "run_1006_range_excursion",
    "run_1007_dropout",
)
COMPARISON_NAMES = tuple(f"run_{2000 + i}_comparison_run_{i:02}" for i in range(1, 4))


class StudyApi:
    """Use one signed-in operator session and the server's workspace authorization boundary."""

    def __init__(self, base_url: str, credentials: dict, workspace_slug: str):
        self.base_url = base_url.rstrip("/")
        self.pending_jobs = False
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "fermplot-alpha-study-adapter/1",
                "Origin": self.base_url,
                "Accept": "application/json",
            }
        )
        principal = self.request("POST", "/api/auth/login", body=credentials)
        self.principal_id = principal["id"]
        self.workspace_id = select_workspace(principal["workspaces"], workspace_slug)
        self.session.headers["X-Workspace-ID"] = self.workspace_id

    def request(self, method: str, path: str, *, body=None, headers=None):
        """Return a successful JSON response or refuse with the server's bounded diagnostic."""
        response = self.session.request(
            method,
            self.base_url + path,
            json=body,
            headers=headers,
            timeout=60,
        )
        if not response.ok:
            raise RuntimeError(
                f"{method} {path}: HTTP {response.status_code}: {response.text[:2000]}"
            )
        return response.json() if response.content else None

    def page(self, path: str, key: str) -> list[dict]:
        """Read every bounded metadata page without fetching measurement observations."""
        rows = []
        while True:
            page = self.request("GET", f"{path}?limit=200&offset={len(rows)}")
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

    def wait_batch(self, experiment_id: str, batch_id: str, expected: int) -> list[dict]:
        """Await one bounded batch before revoking its session or admitting another batch."""
        deadline = time.monotonic() + 600
        delay = 2
        while True:
            page = self.request(
                "GET",
                f"/api/experiments/{experiment_id}/response-jobs?batch_id={batch_id}&limit=200",
            )
            if page["total"] != expected or len(page["jobs"]) != expected:
                raise RuntimeError("Response batch cardinality differs from the admitted selection")
            jobs = page["jobs"]
            if all(job["state"] in {"succeeded", "failed", "cancelled"} for job in jobs):
                self.pending_jobs = False
                return jobs
            if time.monotonic() >= deadline:
                raise RuntimeError("Response batch still active after 600s; session retained")
            time.sleep(delay)
            delay = min(delay * 2, 15)


class Journal:
    """Retain exact command bodies and preconditions so an interrupted invocation can replay."""

    def __init__(self, path: Path, identity: dict):
        self.path = path
        self.data = (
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
        body: dict,
        experiment_id: str | None = None,
    ) -> dict:
        """Send or replay one unchanged authored command, preserving its original If-Match."""
        saved = self.data["steps"].get(step)
        if saved is None:
            headers = {
                "Idempotency-Key": "alpha-study-" + sha256_json([self.data["identity"], step])
            }
            if experiment_id is not None:
                detail = api.request("GET", f"/api/experiments/{experiment_id}")
                headers["If-Match"] = f'"experiment:{experiment_id}:{detail["record_revision"]}"'
            saved = {"method": method, "path": path, "body": body, "headers": headers}
            self.data["steps"][step] = saved
            self.save()
        if (saved["method"], saved["path"], saved["body"]) != (method, path, body):
            raise ValueError(f"Command changed on resume: {step}")
        if "receipt" not in saved:
            saved["receipt"] = api.request(method, path, body=body, headers=saved["headers"])
            self.save()
        return saved["receipt"]


def build_plan(entries: list[dict], runs: list[dict], responses: dict) -> list[dict]:
    """Match retained fixture identities and describe retrospective synthetic study authoring."""
    by_name = defaultdict(list)
    for run in runs:
        by_name[run["name"]].append(run)

    def selected(name):
        matches = by_name[name]
        if len(matches) != 1 or matches[0]["status"] != "completed":
            raise ValueError(f"Expected one completed source run: {name}")
        return matches[0]

    studies = []
    for name, names, objective in (
        (
            "Sensor and range challenge fixtures",
            QA_NAMES,
            "Inspect temperature warmup, invalid glucose, range excursions "
            "and dropout in synthetic data.",
        ),
        (
            "Three-run process comparison",
            COMPARISON_NAMES,
            "Compare three synthetic process trajectories using identical response definitions.",
        ),
    ):
        studies.append(
            {
                "metadata": {
                    "name": name,
                    "experiment_type": "characterization",
                    "program": "Synthetic QA",
                    "objective": objective,
                    "description": "Retrospective grouping of the existing v2 synthetic fixtures. "
                    "Scenario labels come from retained source filenames. These are software "
                    "demonstrations, not biological replicates or experimental validation.",
                },
                "runs": [
                    {
                        "id": selected(n)["id"],
                        "name": n,
                        "conditions": {"Source scenario": n.removeprefix("run_")},
                    }
                    for n in names
                ],
                "responses": responses["default"],
            }
        )
    programs = defaultdict(list)
    for entry in entries:
        run = selected(entry["run_name"])
        for field in ("seed", "model_key", "program", "site", "scale_l"):
            if run.get(field) != entry[field]:
                raise ValueError(f"Source metadata differs: {entry['run_name']} {field}")
        programs[entry["program"]].append((entry, run))
    for program, items in sorted(programs.items()):
        first = items[0][0]
        studies.append(
            {
                "metadata": {
                    "name": f"{program} — {first['product']} history",
                    "experiment_type": "characterization",
                    "program": program,
                    "objective": f"Explore synthetic {first['organism']} process variation "
                    "across sites, working volumes and simulation profiles.",
                    "description": f"Six retained simulations for {first['product']}. "
                    "This retrospective demonstration deliberately spans source metadata; "
                    "it is not a randomized design or a replicated biological experiment. "
                    "Recorded conditions describe the generator scenario, not independently "
                    "measured operating conditions. Responses use retained observations only.",
                },
                "runs": [
                    {
                        "id": run["id"],
                        "name": run["name"],
                        "conditions": {
                            "Site": entry["site"],
                            "Working volume": f"{entry['scale_l']:g} L",
                            "Simulation profile": entry["anomaly_profile"],
                        },
                        "source_key": entry["corpus_run_key"],
                    }
                    for entry, run in items
                ],
                "responses": responses.get(first["model_key"], responses["default"]),
            }
        )
    for study in studies:
        ExperimentCreate.model_validate(study["metadata"])
        ResponseBatch.model_validate({"responses": study["responses"]})
    return studies


def apply_plan(api: StudyApi, plan: list[dict], journal: Journal) -> list[dict]:
    """Create studies, bind existing executions and queue bounded reviewed response selections."""
    results = []
    existing = api.page("/api/experiments", "experiments")
    runs = {run["id"]: run for run in api.page("/api/runs", "runs")}
    for study in plan:
        create_step = sha256_json(study["metadata"]["name"])[:16] + ":create"
        saved = journal.data["steps"].get(create_step, {})
        expected_home = saved.get("receipt", {}).get("result", {}).get("id")
        for run in study["runs"]:
            if runs[run["id"]]["experiment_id"] not in (None, expected_home):
                raise ValueError(f"Run already belongs to another study: {run['name']}")
    for study in plan:
        name = study["metadata"]["name"]
        prefix = sha256_json(name)[:16]
        create_step = prefix + ":create"
        if create_step not in journal.data["steps"] and any(e["name"] == name for e in existing):
            raise ValueError(f"Study already exists without this journal: {name}")
        receipt = journal.command(api, create_step, "POST", "/api/experiments", study["metadata"])
        experiment_id = receipt["result"]["id"]
        path = f"/api/experiments/{experiment_id}"
        for run in study["runs"]:
            if runs[run["id"]]["experiment_id"] not in (None, experiment_id):
                raise ValueError(f"Run already belongs to another study: {run['name']}")
        bindings = [
            {
                "run_id": run["id"],
                "unit": {
                    "label": run["name"],
                    "position": index,
                    "sample_role": "treatment",
                    "design_role": "unspecified",
                    "replicate_kind": "unspecified",
                    "note": "Retrospectively authored synthetic scenario; treatment denotes the "
                    "simulated process execution, with no inferred control or replication.",
                },
            }
            for index, run in enumerate(study["runs"], 1)
        ]
        journal.command(
            api, prefix + ":bind", "POST", path + "/runs", {"bindings": bindings}, experiment_id
        )
        values = defaultdict(set)
        for run in study["runs"]:
            for field, value in run["conditions"].items():
                values[field].add(value)
        factors = [
            {"name": field, "kind": "categorical", "position": index, "levels": sorted(levels)}
            for index, (field, levels) in enumerate(values.items(), 1)
        ]
        journal.command(
            api, prefix + ":factors", "PUT", path + "/factors", {"factors": factors}, experiment_id
        )
        factor_ids = {f["name"]: f["id"] for f in api.page(path + "/factors", "factors")}
        units = {u["current_run_id"]: u["id"] for u in api.page(path + "/design-units", "units")}
        assignments = [
            {
                "unit_id": units[run["id"]],
                "factor_id": factor_ids[field],
                "kind": "recorded",
                "value_categorical": value,
                "provenance": "Retained synthetic source metadata: "
                + run.get("source_key", run["name"]),
            }
            for run in study["runs"]
            for field, value in run["conditions"].items()
        ]
        journal.command(
            api,
            prefix + ":conditions",
            "PUT",
            path + "/conditions",
            {"assignments": assignments},
            experiment_id,
        )
        previews = journal.data.setdefault("previews", {})
        recorded = previews.setdefault(prefix, [])
        for response in study["responses"][len(recorded) :]:
            preview = api.request(
                "POST",
                path + "/responses/preview",
                body={"run_id": study["runs"][0]["id"], "spec": response["spec"]},
            )
            recorded.append({"label": response["label"], "preview": preview})
            journal.save()
        for preview in previews[prefix]:
            outcome = preview["preview"]["snapshot"]["result"]
            if outcome["value"] is None or outcome["accounting"]["included"] == 0:
                raise ValueError(f"Representative preview has no value: {json.dumps(outcome)}")
        journal.command(
            api,
            prefix + ":responses",
            "PUT",
            path + "/responses",
            {"responses": study["responses"]},
            experiment_id,
        )
        definitions = api.page(path + "/responses", "responses")
        api.request("POST", "/api/auth/refresh")
        api.pending_jobs = True
        queued = journal.command(
            api,
            prefix + ":recompute",
            "POST",
            path + "/responses/recompute",
            {
                "run_ids": [run["id"] for run in study["runs"]],
                "spec_version_ids": [row["active_spec"]["id"] for row in definitions],
            },
            experiment_id,
        )
        jobs = api.wait_batch(
            experiment_id, queued["result"]["id"], len(study["runs"]) * len(definitions)
        )
        failures = [
            {"id": job["id"], "state": job["state"], "failure_code": job["failure_code"]}
            for job in jobs
            if job["state"] != "succeeded"
        ]
        result = {
            "name": name,
            "experiment_id": experiment_id,
            "runs": len(study["runs"]),
            "batch_id": queued["result"]["id"],
            "succeeded_jobs": len(jobs) - len(failures),
            "failures": failures,
        }
        results.append(result)
        print(json.dumps(result), flush=True)
        if failures:
            raise RuntimeError(f"Response batch failed: {json.dumps(failures)}")
    return results


def refresh_existing_study(api: StudyApi, journal: Journal) -> dict:
    """Recompute retained M1 definitions after pilot-plan activation without changing its design."""
    matches = [
        row
        for row in api.page("/api/experiments", "experiments")
        if row["name"] == "M1 prototype glucose study"
    ]
    if len(matches) != 1:
        raise ValueError("Expected the existing M1 prototype glucose study")
    experiment_id = matches[0]["id"]
    runs = sorted(
        run["id"] for run in api.page("/api/runs", "runs") if run["experiment_id"] == experiment_id
    )
    definitions = api.page(f"/api/experiments/{experiment_id}/responses", "responses")
    versions = [row["active_spec"]["id"] for row in definitions if row["retired_at"] is None]
    if len(runs) != 4 or len(versions) != 3:
        raise ValueError(
            "Existing M1 selection differs from the reviewed four-run/three-response study"
        )
    api.request("POST", "/api/auth/refresh")
    api.pending_jobs = True
    receipt = journal.command(
        api,
        "existing-m1:recompute",
        "POST",
        f"/api/experiments/{experiment_id}/responses/recompute",
        {"run_ids": runs, "spec_version_ids": versions},
        experiment_id,
    )
    jobs = api.wait_batch(experiment_id, receipt["result"]["id"], len(runs) * len(versions))
    failures = [job for job in jobs if job["state"] != "succeeded"]
    result = {
        "name": matches[0]["name"],
        "experiment_id": experiment_id,
        "succeeded_jobs": len(jobs) - len(failures),
        "failures": [{"id": job["id"], "failure_code": job["failure_code"]} for job in failures],
    }
    print(json.dumps(result), flush=True)
    if failures:
        raise RuntimeError("Existing M1 recompute has failed jobs")
    return result


def main() -> None:
    """Print a dry-run manifest, or apply it with a required restart journal."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credentials", type=Path, required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--responses", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.apply and args.journal is None:
        parser.error("--apply requires --journal (retain it for every restart)")
    credentials = json.loads(args.credentials.read_text())
    api = StudyApi(
        args.base_url, {key: credentials[key] for key in ("email", "password")}, args.workspace
    )
    try:
        entries = read_manifest(args.manifest)
        plan = build_plan(
            entries, api.page("/api/runs", "runs"), json.loads(args.responses.read_text())
        )
        identity = {
            "base_url": api.base_url,
            "workspace_id": api.workspace_id,
            "principal_id": api.principal_id,
            "plan_digest": sha256_json(plan),
        }
        args.output.write_text(json.dumps({**identity, "studies": plan}, indent=2) + "\n")
        if args.apply:
            journal = Journal(args.journal, identity)
            apply_plan(api, plan, journal)
            refresh_existing_study(api, journal)
        else:
            print(
                json.dumps(
                    {**identity, "studies": len(plan), "runs": sum(len(s["runs"]) for s in plan)}
                )
            )
    finally:
        api.close()


if __name__ == "__main__":
    main()
