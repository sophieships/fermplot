"""Arrange the alpha synthetic fixtures into studies through authenticated authoring commands."""

import argparse
import json
import os
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path

import requests
from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.corpus.loader import read_manifest
from app.db.corpus.studies import StudiesSidecar, StudyDefinition, condition_text
from app.db.seed_demo_corpus import select_workspace
from app.schemas.experiment_design import ConditionBatch, FactorBatch, UnitBatch
from app.schemas.experiment_lifecycle import CompleteExperiment
from app.schemas.experiment_membership import ExecutionBindingBatch
from app.schemas.experiment_references import ReferenceRunAdd
from app.schemas.experiment_responses import ResponseBatch
from app.schemas.experiments import ExperimentCreate

QA_NAMES = (
    "run_1004_temp_warmup",
    "run_1005_negative_glucose",
    "run_1006_range_excursion",
    "run_1007_dropout",
)
COMPARISON_NAMES = tuple(f"run_{2000 + i}_comparison_run_{i:02}" for i in range(1, 4))
# The server's default RATE_LIMIT_WRITE is 30 per minute per principal.
WRITE_INTERVAL_S = 60 / 30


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

    def wait_batch(self, experiment_id: str, batch_id: str, expected: int) -> list[dict]:
        """Await one bounded batch before revoking its session or admitting another batch."""
        deadline = time.monotonic() + 600
        delay = 2
        while True:
            jobs = self.page(
                f"/api/experiments/{experiment_id}/response-jobs?batch_id={batch_id}", "jobs"
            )
            if len(jobs) != expected:
                raise RuntimeError("Response batch cardinality differs from the admitted selection")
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
        idempotency_key: str | None = None,
    ) -> dict:
        """Send or replay one unchanged authored command, preserving its original If-Match."""
        saved = self.data["steps"].get(step)
        if saved is None:
            headers = {
                "Idempotency-Key": idempotency_key
                or "alpha-study-" + canonical_digest([self.data["identity"], step], ASCII_COMPACT)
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
            (
                "Inspect temperature warmup, invalid glucose, range excursions "
                "and dropout in synthetic data."
            ),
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
        create_step = canonical_digest(study["metadata"]["name"], ASCII_COMPACT)[:16] + ":create"
        saved = journal.data["steps"].get(create_step, {})
        expected_home = saved.get("receipt", {}).get("result", {}).get("id")
        for run in study["runs"]:
            if runs[run["id"]]["experiment_id"] not in (None, expected_home):
                raise ValueError(f"Run already belongs to another study: {run['name']}")
    for study in plan:
        name = study["metadata"]["name"]
        prefix = canonical_digest(name, ASCII_COMPACT)[:16]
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


# ---------------------------------------------------------------------------------------
# Designed studies from a ``studies.json`` sidecar
# ---------------------------------------------------------------------------------------


def load_sidecar(path: Path) -> StudiesSidecar:
    """Validate a generated ``studies.json``."""
    return StudiesSidecar.model_validate(json.loads(path.read_text()))


def load_catalog(api: StudyApi) -> dict:
    """Metric codes and unit symbols the deployment can resolve, by identity."""
    metrics = {
        row["code"]: row["id"] for row in api.page("/api/metrics?include_inactive=false", "metrics")
    }
    units = {row["symbol"]: row["id"] for row in api.request("GET", "/api/units")}
    return {"metrics": metrics, "units": units}


def resolve_corpus_runs(api: StudyApi, sidecar: StudiesSidecar) -> dict[str, dict]:
    """Map every corpus run key the sidecar needs to its loaded, completed run."""
    needed = sidecar.all_run_keys()
    listed = api.page(f"/api/runs?campaign={sidecar.corpus_name}", "runs")
    resolved: dict[str, dict] = {}
    for run in listed:
        detail = api.request("GET", f"/api/runs/{run['id']}")
        metadata = detail.get("metadata") or detail.get("run_metadata") or {}
        key = metadata.get("corpus_run_key")
        if key not in needed:
            continue
        if key in resolved:
            raise ValueError(f"Corpus run key loaded twice: {key}")
        if run["status"] != "completed":
            raise ValueError(f"Corpus run is not completed: {key} ({run['status']})")
        resolved[key] = {**run, "corpus_run_key": key}
    missing = sorted(needed - resolved.keys())
    if missing:
        raise ValueError(f"Corpus runs not loaded in this workspace: {missing}")
    return resolved


def elapsed_time_sources(api: StudyApi, runs: dict[str, dict]) -> list[dict]:
    """Return every relative-frame source of the resolved corpus runs and whether it is aligned."""
    sources = []
    for key, run in sorted(runs.items()):
        for source in api.page(f"/api/runs/{run['id']}/data-sources", "data_sources"):
            if source["origin_provenance"] == "relative_frame":
                sources.append(
                    {
                        "corpus_run_key": key,
                        "run_id": run["id"],
                        "data_source_id": source["id"],
                        "aligned": source["clock_alignment"] is not None,
                    }
                )
    return sources


def plan_clock_alignments(api: StudyApi, runs: dict[str, dict]) -> list[dict]:
    """List the run-zero declarations the corpus's unaligned elapsed-time sources need."""
    return [
        {key: source[key] for key in ("corpus_run_key", "run_id", "data_source_id")}
        for source in elapsed_time_sources(api, runs)
        if not source["aligned"]
    ]


def apply_clock_alignments(
    api: StudyApi,
    declarations: list[dict],
    journal: Journal,
    *,
    interval_s: float = WRITE_INTERVAL_S,
    budget_s: float = 120.0,
) -> int:
    """Declare run-zero alignment on each planned source and return how many were sent."""
    sent = 0
    for declaration in declarations:
        source_id = declaration["data_source_id"]
        step = f"clock-alignment:{source_id}"
        if "receipt" in journal.data["steps"].get(step, {}):
            continue
        deadline = time.monotonic() + budget_s
        delay = 1.0
        while True:
            try:
                journal.command(
                    api,
                    step,
                    "PUT",
                    f"/api/data-sources/{source_id}/clock-alignment",
                    {"kind": "run_zero"},
                    idempotency_key=str(
                        uuid.uuid5(uuid.NAMESPACE_URL, f"fermplot:clock-alignment:{source_id}")
                    ),
                )
                break
            except RuntimeError as exc:
                if "HTTP 429" not in str(exc) or time.monotonic() >= deadline:
                    raise
            time.sleep(delay)
            delay = min(delay * 2, 30.0)
        sent += 1
        time.sleep(interval_s)
    return sent


def verify_clock_alignments(api: StudyApi, runs: dict[str, dict]) -> int:
    """Refuse unless every relative-frame source of the corpus runs is aligned; return the count."""
    sources = elapsed_time_sources(api, runs)
    unaligned = [s["data_source_id"] for s in sources if not s["aligned"]]
    if unaligned:
        raise RuntimeError(f"Corpus sources without a clock alignment: {unaligned}")
    return len(sources)


def _condition_value(value) -> dict:
    if isinstance(value, str):
        return {"value_categorical": value}
    return {"value_numeric": condition_text(value)}


def build_study_plan(sidecar: StudiesSidecar, runs: dict[str, dict], catalog: dict) -> list[dict]:
    """Resolve one sidecar into exact command bodies, refusing unknown catalog identities."""
    plan = []
    for study in sidecar.studies:
        plan.append(_study_commands(study, runs, catalog))
    return plan


def _study_commands(study: StudyDefinition, runs: dict[str, dict], catalog: dict) -> dict:
    metadata = {
        "name": study.name,
        "experiment_type": study.experiment_type,
        "program": study.program,
        "objective": study.objective,
        "description": study.description,
    }
    ExperimentCreate.model_validate(metadata)
    factors = []
    for factor in study.factors:
        # The design API keeps levels on categorical factors only (a numeric factor's levels
        # live in the planned unit values) and reserves the dimensionless flag for numeric
        # factors; the sidecar marks categorical factors dimensionless for its own checks.
        categorical = factor.kind == "categorical"
        body = {
            "name": factor.name,
            "kind": factor.kind,
            "position": factor.position,
            "dimensionless": False if categorical else factor.dimensionless,
            "levels": factor.level_strings() if categorical else None,
        }
        if factor.unit is not None:
            body["unit_id"] = _catalog_id(catalog["units"], factor.unit, "unit", study.key)
        factors.append(body)
    if factors:
        FactorBatch.model_validate({"factors": factors})
    units = [
        {
            "label": unit.label,
            "position": unit.position,
            "sample_role": unit.sample_role,
            "design_role": unit.design_role,
            "replicate_kind": unit.replicate_kind,
            "block_label": unit.block_label,
            "replicate_group": unit.replicate_group,
            "note": unit.note,
        }
        for unit in study.units
    ]
    UnitBatch.model_validate({"units": units})
    bindings = [
        {"unit_label": unit.label, "run_id": runs[unit.corpus_run_key]["id"]}
        for unit in study.units
        if unit.corpus_run_key is not None
    ]
    conditions = []
    for unit in study.units:
        for name, value in unit.planned.items():
            conditions.append(
                {
                    "unit_label": unit.label,
                    "factor": name,
                    "kind": "planned",
                    **_condition_value(value),
                }
            )
        for name, value in (unit.recorded or {}).items():
            conditions.append(
                {
                    "unit_label": unit.label,
                    "factor": name,
                    "kind": "recorded",
                    "provenance": unit.recorded_provenance,
                    **_condition_value(value),
                }
            )
    if conditions:
        ConditionBatch.model_validate(
            {"assignments": _condition_assignments(conditions, *_placeholder_ids(study))}
        )
    references = [
        {
            "run_id": runs[reference.corpus_run_key]["id"],
            "label": reference.label,
            "position": reference.position,
        }
        for reference in study.references
    ]
    for reference in references:
        ReferenceRunAdd.model_validate(reference)
    responses = []
    for response in study.responses:
        metric_id = _catalog_id(catalog["metrics"], response.metric_code, "metric", study.key)
        unit_id = (
            None
            if response.unit is None
            else _catalog_id(catalog["units"], response.unit, "unit", study.key)
        )
        responses.append(response.upsert(metric_id, unit_id))
    if responses:
        ResponseBatch.model_validate({"responses": responses})
    lifecycle = study.lifecycle.model_dump()
    if lifecycle["status"] == "completed":
        CompleteExperiment.model_validate(
            {
                "action": "complete",
                "conclusion": lifecycle["conclusion"],
                "acknowledge_incomplete": lifecycle["acknowledge_incomplete_reason"] is not None,
                "reason": lifecycle["acknowledge_incomplete_reason"],
            }
        )
    return {
        "key": study.key,
        "metadata": metadata,
        "factors": factors,
        "units": units,
        "bindings": bindings,
        "conditions": conditions,
        "references": references,
        "responses": responses,
        "lifecycle": lifecycle,
        "runs": [{"id": b["run_id"], "unit_label": b["unit_label"]} for b in bindings],
    }


def _placeholder_ids(study: StudyDefinition) -> tuple[dict[str, str], dict[str, str]]:
    def identity(kind: str, name: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"study:{study.key}:{kind}:{name}"))

    return (
        {unit.label: identity("unit", unit.label) for unit in study.units},
        {factor.name: identity("factor", factor.name) for factor in study.factors},
    )


def _condition_assignments(
    conditions: list[dict], unit_ids: dict[str, str], factor_ids: dict[str, str]
) -> list[dict]:
    assignments = []
    for cell in conditions:
        assignment = {
            "unit_id": unit_ids[cell["unit_label"]],
            "factor_id": factor_ids[cell["factor"]],
            "kind": cell["kind"],
        }
        for field in ("value_numeric", "value_categorical", "provenance"):
            if field in cell:
                assignment[field] = cell[field]
        assignments.append(assignment)
    return assignments


def _catalog_id(table: dict[str, str], key: str, what: str, study_key: str) -> str:
    try:
        return table[key]
    except KeyError:
        raise ValueError(
            f"Study {study_key}: {what} {key!r} is not in this deployment's catalog"
        ) from None


def apply_study_plan(api: StudyApi, plan: list[dict], journal: Journal) -> list[dict]:
    """Author every designed study through retained, replayable commands."""
    results = []
    existing = api.page("/api/experiments", "experiments")
    runs = {run["id"]: run for run in api.page("/api/runs", "runs")}
    bound_by: dict[str, str] = {}
    for study in plan:
        for run in study["runs"]:
            other = bound_by.setdefault(run["id"], study["key"])
            if other != study["key"]:
                raise ValueError(
                    f"Studies {other} and {study['key']} both bind run {run['id']}; "
                    "a run belongs to one study"
                )
    for study in plan:
        prefix = f"study:{study['key']}"
        saved = journal.data["steps"].get(prefix + ":create", {})
        expected_home = saved.get("receipt", {}).get("result", {}).get("id")
        for run in study["runs"]:
            if runs[run["id"]]["experiment_id"] not in (None, expected_home):
                raise ValueError(
                    f"Run already belongs to another study: {run['unit_label']} ({run['id']})"
                )
    for study in plan:
        results.append(_apply_study(api, study, journal, existing, runs))
    return results


def _apply_study(
    api: StudyApi, study: dict, journal: Journal, existing: list[dict], runs: dict
) -> dict:
    name = study["metadata"]["name"]
    prefix = f"study:{study['key']}"
    create_step = prefix + ":create"
    # An archived study of the same name is history, not a home: only a live one blocks
    # re-authoring without its journal.
    live = (e for e in existing if e.get("status") != "archived")
    if create_step not in journal.data["steps"] and any(e["name"] == name for e in live):
        raise ValueError(f"Study already exists without this journal: {name}")
    receipt = journal.command(api, create_step, "POST", "/api/experiments", study["metadata"])
    experiment_id = receipt["result"]["id"]
    path = f"/api/experiments/{experiment_id}"
    for run in study["runs"]:
        if runs[run["id"]]["experiment_id"] not in (None, experiment_id):
            raise ValueError(f"Run already belongs to another study: {run['unit_label']}")
    if study["factors"]:
        journal.command(
            api,
            prefix + ":factors",
            "PUT",
            path + "/factors",
            {"factors": study["factors"]},
            experiment_id,
        )
    journal.command(
        api,
        prefix + ":units",
        "PUT",
        path + "/design-units",
        {"units": study["units"]},
        experiment_id,
    )
    unit_ids = {u["label"]: u["id"] for u in api.page(path + "/design-units", "units")}
    missing = [u["label"] for u in study["units"] if u["label"] not in unit_ids]
    if missing:
        raise RuntimeError(f"Design units not visible after authoring: {missing}")
    if study["bindings"]:
        bindings = [
            {"run_id": b["run_id"], "unit_id": unit_ids[b["unit_label"]]} for b in study["bindings"]
        ]
        ExecutionBindingBatch.model_validate({"bindings": bindings})
        journal.command(
            api, prefix + ":bind", "POST", path + "/runs", {"bindings": bindings}, experiment_id
        )
    if study["conditions"]:
        factor_ids = {f["name"]: f["id"] for f in api.page(path + "/factors", "factors")}
        assignments = _condition_assignments(study["conditions"], unit_ids, factor_ids)
        ConditionBatch.model_validate({"assignments": assignments})
        journal.command(
            api,
            prefix + ":conditions",
            "PUT",
            path + "/conditions",
            {"assignments": assignments},
            experiment_id,
        )
    for reference in study["references"]:
        journal.command(
            api,
            f"{prefix}:reference:{reference['position']}",
            "POST",
            path + "/reference-runs",
            reference,
            experiment_id,
        )
    result = {
        "key": study["key"],
        "name": name,
        "experiment_id": experiment_id,
        "units": len(study["units"]),
        "runs": len(study["runs"]),
        "references": len(study["references"]),
    }
    if study["responses"] and study["runs"]:
        result.update(_author_responses(api, study, journal, prefix, path, experiment_id))
    result["status"] = _transition_lifecycle(api, study, journal, prefix, path, experiment_id)
    print(json.dumps(result), flush=True)
    if result.get("failures"):
        raise RuntimeError(f"Response batch failed: {json.dumps(result['failures'])}")
    return result


def _preview_with_backoff(api: StudyApi, path: str, body: dict, *, budget_s: float = 120.0):
    """Preview one response, waiting out the server's per-principal preparation limit.

    Previews prepare retained inputs asynchronously and the server admits only a couple per
    principal at a time (HTTP 429 ``preparation_concurrency_exceeded``); a study with several
    responses simply has to wait for the earlier ones to settle.
    """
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


def _author_responses(
    api: StudyApi, study: dict, journal: Journal, prefix: str, path: str, experiment_id: str
) -> dict:
    previews = journal.data.setdefault("previews", {})
    recorded = previews.setdefault(prefix, [])
    representative = study["runs"][0]["id"]
    for response in study["responses"][len(recorded) :]:
        try:
            preview = _preview_with_backoff(
                api, path, {"run_id": representative, "spec": response["spec"]}
            )
        except RuntimeError as exc:
            raise RuntimeError(
                f"Preview refused for {study['key']} response {response['label']!r}; check "
                f"that its metric and unit are in the active pilot plan: {exc}"
            ) from exc
        recorded.append({"label": response["label"], "preview": preview})
        journal.save()
    for preview in recorded:
        outcome = preview["preview"]["snapshot"]["result"]
        if outcome["value"] is None or outcome["accounting"]["included"] == 0:
            raise ValueError(
                f"Representative preview for {study['key']} {preview['label']!r} has no "
                f"value: {json.dumps(outcome)}"
            )
    journal.command(
        api,
        prefix + ":responses",
        "PUT",
        path + "/responses",
        {"responses": study["responses"]},
        experiment_id,
    )
    definitions = [
        row for row in api.page(path + "/responses", "responses") if row["retired_at"] is None
    ]
    api.request("POST", "/api/auth/refresh")
    api.pending_jobs = True
    run_ids = [run["id"] for run in study["runs"]]
    queued = journal.command(
        api,
        prefix + ":recompute",
        "POST",
        path + "/responses/recompute",
        {"run_ids": run_ids, "spec_version_ids": [r["active_spec"]["id"] for r in definitions]},
        experiment_id,
    )
    jobs = api.wait_batch(experiment_id, queued["result"]["id"], len(run_ids) * len(definitions))
    failures = [
        {"id": job["id"], "state": job["state"], "failure_code": job["failure_code"]}
        for job in jobs
        if job["state"] != "succeeded"
    ]
    return {
        "batch_id": queued["result"]["id"],
        "succeeded_jobs": len(jobs) - len(failures),
        "failures": failures,
    }


def _transition_lifecycle(
    api: StudyApi, study: dict, journal: Journal, prefix: str, path: str, experiment_id: str
) -> str:
    """Bring the study to the sidecar's lifecycle state; binding already made it active."""
    target = study["lifecycle"]["status"]
    status = api.request("GET", path)["status"]
    if status == "planned" and target in ("active", "completed"):
        journal.command(
            api,
            prefix + ":start",
            "POST",
            path + "/transitions",
            {"action": "start"},
            experiment_id,
        )
        status = "active"
    if status == "active" and target == "completed":
        body = {
            "action": "complete",
            "conclusion": study["lifecycle"]["conclusion"],
            "acknowledge_incomplete": study["lifecycle"]["acknowledge_incomplete_reason"]
            is not None,
        }
        if body["acknowledge_incomplete"]:
            body["reason"] = study["lifecycle"]["acknowledge_incomplete_reason"]
        journal.command(
            api, prefix + ":complete", "POST", path + "/transitions", body, experiment_id
        )
        status = "completed"
    if status != target:
        raise RuntimeError(
            f"Study {study['key']} is {status}; the sidecar asks for {target} and no "
            "transition from here is authored by this adapter"
        )
    return status


def verify_studies(api: StudyApi, sidecar: StudiesSidecar) -> dict[str, int]:
    """Refuse unless every declared study exists in the workspace with all its runs bound."""
    experiments = [
        row for row in api.page("/api/experiments", "experiments") if row["status"] != "archived"
    ]
    if not experiments:
        raise RuntimeError(
            f"The workspace has no experiments; the sidecar declares {len(sidecar.studies)}"
        )
    by_name = {row["name"]: row["id"] for row in experiments}
    bound = Counter(run["experiment_id"] for run in api.page("/api/runs", "runs"))
    counts = {}
    problems = []
    for study in sidecar.studies:
        experiment_id = by_name.get(study.name)
        if experiment_id is None:
            problems.append(f"{study.key}: no study named {study.name!r}")
            continue
        counts[study.key] = bound[experiment_id]
        if counts[study.key] != len(study.run_keys()):
            problems.append(
                f"{study.key}: {counts[study.key]} runs bound, the sidecar binds "
                f"{len(study.run_keys())}"
            )
    if problems:
        raise RuntimeError("Studies differ from the sidecar: " + "; ".join(problems))
    return counts


def main() -> None:
    """Print a dry-run manifest, or apply it with a required restart journal."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credentials", type=Path, required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--manifest", type=Path, help="Retrospective mode: subset manifest.")
    parser.add_argument("--responses", type=Path, help="Retrospective mode: response file.")
    parser.add_argument("--studies", type=Path, help="Designed mode: generated studies.json.")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Designed mode: check the workspace's studies against the sidecar and author nothing.",
    )
    args = parser.parse_args()
    if args.verify and (args.studies is None or args.apply):
        parser.error("--verify takes --studies and no --apply (--apply already verifies)")
    if args.output is None and not args.verify:
        parser.error("--output is required unless --verify")
    if args.apply and args.journal is None:
        parser.error("--apply requires --journal (retain it for every restart)")
    if args.studies is None and (args.manifest is None or args.responses is None):
        parser.error("give --studies, or both --manifest and --responses")
    if args.studies is not None and (args.manifest is not None or args.responses is not None):
        parser.error("--studies replaces --manifest/--responses")
    credentials = json.loads(args.credentials.read_text())
    api = StudyApi(
        args.base_url, {key: credentials[key] for key in ("email", "password")}, args.workspace
    )
    try:
        if args.verify:
            sidecar = load_sidecar(args.studies)
            print(json.dumps(verify_studies(api, sidecar)))
            aligned = verify_clock_alignments(api, resolve_corpus_runs(api, sidecar))
            print(json.dumps({"clock_alignments": aligned}))
            return
        declarations: list[dict] = []
        corpus_runs: dict[str, dict] = {}
        if args.studies is not None:
            sidecar = load_sidecar(args.studies)
            corpus_runs = resolve_corpus_runs(api, sidecar)
            plan = build_study_plan(sidecar, corpus_runs, load_catalog(api))
            declarations = plan_clock_alignments(api, corpus_runs)
            mode = "studies"
        else:
            entries = read_manifest(args.manifest)
            plan = build_plan(
                entries, api.page("/api/runs", "runs"), json.loads(args.responses.read_text())
            )
            mode = "retrospective"
        identity = {
            "base_url": api.base_url,
            "workspace_id": api.workspace_id,
            "principal_id": api.principal_id,
            "plan_digest": canonical_digest(plan, ASCII_COMPACT),
        }
        if mode == "studies":
            # Retrospective journals predate this key; leave their identity unchanged.
            identity["mode"] = mode
        output = {**identity, "studies": plan}
        if mode == "studies":
            output["clock_alignments"] = declarations
        args.output.write_text(json.dumps(output, indent=2) + "\n")
        if args.apply:
            journal = Journal(args.journal, identity)
            if mode == "studies":
                apply_clock_alignments(api, declarations, journal)
                apply_study_plan(api, plan, journal)
                print(json.dumps(verify_studies(api, sidecar)))
                aligned = verify_clock_alignments(api, corpus_runs)
                print(json.dumps({"clock_alignments": aligned}))
            else:
                apply_plan(api, plan, journal)
                refresh_existing_study(api, journal)
        else:
            print(
                json.dumps(
                    {
                        **identity,
                        "studies": len(plan),
                        "runs": sum(len(s["runs"]) for s in plan),
                        "clock_alignments": len(declarations),
                    }
                )
            )
    finally:
        api.close()


if __name__ == "__main__":
    main()
