"""Arrange the alpha synthetic fixtures into studies through authenticated authoring commands."""

import argparse
import json
import time
import uuid
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import JsonValue

from app.core.digests import ASCII_COMPACT, canonical_digest
from app.db.corpus.studies import (
    StudiesSidecar,
    StudyDefinition,
    StudyResponse,
)
from app.db.corpus.study_design import ConditionValue, condition_text
from app.db.demo_productivity import author_productivity_runs, plan_productivity_runs
from app.db.demo_study_inputs import (
    load_catalog,
    load_sidecar,
    manifest_run_keys,
    resolve_corpus_runs,
)
from app.db.study_api import Journal, StudyApi, active_responses, preview_with_backoff
from app.schemas.analysis_plans import AnalysisPlanV1
from app.schemas.experiment_design import ConditionBatch, FactorBatch, UnitBatch
from app.schemas.experiment_lifecycle import CompleteExperiment, StartExperiment
from app.schemas.experiment_membership import ExecutionBindingBatch
from app.schemas.experiment_references import ReferenceRunAdd
from app.schemas.experiment_responses import ResponseBatch
from app.schemas.experiments import ExperimentCreate

# The server's default RATE_LIMIT_WRITE is 30 per minute per principal.
WRITE_INTERVAL_S = 60 / 30


def _run_times(runs: Iterable[Mapping[str, object]], field: str) -> Iterator[datetime]:
    for run in runs:
        if (timestamp := run.get(field)) is not None:
            yield datetime.fromisoformat(str(timestamp))


def _authored_start(runs: Iterable[Mapping[str, object]]) -> dict[str, JsonValue] | None:
    started_at = min(_run_times(runs, "run_start_ts_utc"), default=None)
    if started_at is None:
        return None
    body: dict[str, JsonValue] = {"action": "start", "started_at": started_at.isoformat()}
    StartExperiment.model_validate(body)
    return body


def elapsed_time_sources(
    api: StudyApi, runs: dict[str, dict[str, Any]]
) -> list[dict[str, str | bool]]:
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


def plan_clock_alignments(
    api: StudyApi, runs: dict[str, dict[str, Any]]
) -> list[dict[str, str | bool]]:
    """List the run-zero declarations the corpus's unaligned elapsed-time sources need."""
    return [
        {key: source[key] for key in ("corpus_run_key", "run_id", "data_source_id")}
        for source in elapsed_time_sources(api, runs)
        if not source["aligned"]
    ]


def apply_clock_alignments(
    api: StudyApi,
    declarations: list[dict[str, str | bool]],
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


def verify_clock_alignments(api: StudyApi, runs: dict[str, dict[str, Any]]) -> int:
    """Refuse unless every relative-frame source of the corpus runs is aligned; return the count."""
    sources = elapsed_time_sources(api, runs)
    unaligned = [s["data_source_id"] for s in sources if not s["aligned"]]
    if unaligned:
        raise RuntimeError(f"Corpus sources without a clock alignment: {unaligned}")
    return len(sources)


def _condition_value(value: ConditionValue) -> dict[str, str]:
    if isinstance(value, str):
        return {"value_categorical": value}
    return {"value_numeric": condition_text(value)}


def build_study_plan(
    sidecar: StudiesSidecar, runs: dict[str, dict[str, Any]], catalog: dict[str, dict[str, str]]
) -> list[dict[str, Any]]:
    """Resolve one sidecar into exact command bodies, refusing unknown catalog identities."""
    plan = []
    for study in sidecar.studies:
        plan.append(_study_commands(study, runs, catalog))
    return plan


def _study_commands(
    study: StudyDefinition, runs: dict[str, dict[str, Any]], catalog: dict[str, dict[str, str]]
) -> dict[str, Any]:
    metadata = {
        "name": study.name,
        "experiment_type": study.experiment_type,
        "program": study.program,
        "objective": study.objective,
        "description": study.description,
    }
    bound_runs = [
        runs[unit.corpus_run_key] for unit in study.units if unit.corpus_run_key is not None
    ]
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
        if not isinstance(response, StudyResponse):
            responses.append(
                response.upsert(
                    lambda code: _catalog_id(catalog["metrics"], code, "metric", study.key)
                )
            )
            continue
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
        completed_at = max(_run_times(bound_runs, "run_end_ts_utc"), default=None)
        if completed_at is not None:
            lifecycle["completed_at"] = completed_at.isoformat()
        CompleteExperiment.model_validate(
            {
                "action": "complete",
                "conclusion": lifecycle["conclusion"],
                "acknowledge_incomplete": lifecycle["acknowledge_incomplete_reason"] is not None,
                "reason": lifecycle["acknowledge_incomplete_reason"],
                **(
                    {"completed_at": lifecycle["completed_at"]}
                    if "completed_at" in lifecycle
                    else {}
                ),
            }
        )
    return {
        "key": study.key,
        "metadata": metadata,
        "start": _authored_start(bound_runs),
        "factors": factors,
        "units": units,
        "bindings": bindings,
        "conditions": conditions,
        "references": references,
        "responses": responses,
        "productivity_runs": plan_productivity_runs(study, runs),
        "analysis_plan": _analysis_declarations(study),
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
    conditions: list[dict[str, Any]], unit_ids: dict[str, str], factor_ids: dict[str, str]
) -> list[JsonValue]:
    assignments = []
    for cell in conditions:
        assignment: dict[str, JsonValue] = {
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


def apply_study_plan(
    api: StudyApi, plan: list[dict[str, Any]], journal: Journal
) -> list[dict[str, object]]:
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
    api: StudyApi,
    study: dict[str, Any],
    journal: Journal,
    existing: list[dict[str, Any]],
    runs: dict[str, dict[str, Any]],
) -> dict[str, object]:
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
    # Binding would otherwise start the study on the transaction clock.
    if start := study["start"]:
        journal.command(api, prefix + ":start", "POST", path + "/transitions", start, experiment_id)
    if study["bindings"]:
        bindings: list[JsonValue] = [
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
        author_productivity_runs(api, journal, prefix, study.get("productivity_runs", ()))
        result.update(_author_responses(api, study, journal, prefix, path, experiment_id))
    result["status"] = _transition_lifecycle(api, study, journal, prefix, path, experiment_id)
    print(json.dumps(result), flush=True)
    if result.get("failures") not in (None, []):
        raise RuntimeError(f"Response batch failed: {json.dumps(result['failures'])}")
    return result


def _author_responses(
    api: StudyApi,
    study: dict[str, Any],
    journal: Journal,
    prefix: str,
    path: str,
    experiment_id: str,
) -> dict[str, str | int | list[dict[str, str | None]]]:
    previews = journal.data.setdefault("previews", {})
    recorded = previews.setdefault(prefix, [])
    representative = study["runs"][0]["id"]
    for response in study["responses"][len(recorded) :]:
        try:
            preview = preview_with_backoff(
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
        payload = preview["preview"]
        if payload.get("kind") == "balance_response_preview":
            outcome = payload["result"]
            has_value = outcome["outcome"] == "value" and outcome["value"] is not None
        else:
            outcome = payload["snapshot"]["result"]
            has_value = outcome["value"] is not None and outcome["accounting"]["included"] > 0
        if not has_value:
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
    balance_labels = {r["label"] for r in study["responses"] if r["spec"]["schema_version"] == 2}
    definitions = [
        row
        for row in active_responses(api, path)
        if row["active_spec"]["spec"]["schema_version"] == 1 or row["label"] in balance_labels
    ]
    if declarations := study.get("analysis_plan"):
        document = _resolve_analysis_plan(api, path, declarations, definitions)
        journal.command(
            api,
            prefix + ":analysis-plan",
            "PUT",
            path + "/analysis-plan",
            {"document": document, "change_reason": "protocol_update"},
            experiment_id,
        )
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
    api: StudyApi,
    study: dict[str, Any],
    journal: Journal,
    prefix: str,
    path: str,
    experiment_id: str,
) -> str:
    """Bring the study to the sidecar's lifecycle state after authoring its evidence."""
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
        if "completed_at" in study["lifecycle"]:
            body["completed_at"] = study["lifecycle"]["completed_at"]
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


def _analysis_declarations(study: StudyDefinition) -> dict[str, Any] | None:
    plan = study.analysis_plan
    if plan is None:
        return None
    return {
        "effects_model": plan.effects_model,
        "factor_codings": plan.factor_codings,
        "upper_limits": {
            r.label: r.range_high
            for r in study.responses
            if r.label == plan.candidate_upper_limit_response
        },
    }


def _resolve_analysis_plan(
    api: StudyApi, path: str, declarations: dict[str, Any], responses: list[dict[str, Any]]
) -> dict[str, JsonValue]:
    factors = {
        f["name"]: f["id"]
        for f in api.page(path + "/factors", "factors")
        if f["retired_at"] is None
    }
    response_ids = {r["label"]: r["id"] for r in responses}
    limits = declarations["upper_limits"]
    return AnalysisPlanV1.model_validate(
        {
            "schema_version": 1,
            "effects_model": declarations["effects_model"],
            "factor_codings": [
                {"factor_id": factors[name], "coding": coding}
                for name, coding in declarations["factor_codings"].items()
            ],
            "response_limits": [
                {"response_id": response_ids[label], "upper": upper}
                for label, upper in limits.items()
            ],
            "constrain_candidates": bool(limits),
        }
    ).model_dump(mode="json")


def verify_studies(api: StudyApi, sidecar: StudiesSidecar) -> dict[str, int]:
    """Check the studies' bound runs and declared analysis plans against the sidecar."""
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
        if (declarations := _analysis_declarations(study)) is not None:
            path = f"/api/experiments/{experiment_id}"
            current = api.request("GET", path + "/analysis-plan")["current"]
            expected = _resolve_analysis_plan(api, path, declarations, active_responses(api, path))
            if current is None or current["document"] != expected:
                problems.append(f"{study.key}: analysis plan differs from the sidecar")
    if problems:
        raise RuntimeError("Studies differ from the sidecar: " + "; ".join(problems))
    return counts


def main() -> None:
    """Print a study plan, apply it with a journal, or verify the workspace."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credentials", type=Path, required=True)
    parser.add_argument("--workspace", required=True)
    parser.add_argument(
        "--studies",
        type=Path,
        required=True,
        help="Path to the generated studies.json beside its manifest.jsonl.",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--journal", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Check the workspace's studies and clock alignments against the sidecar.",
    )
    args = parser.parse_args()
    if args.verify and args.apply:
        parser.error("--verify cannot be combined with --apply (--apply already verifies)")
    if args.output is None and not args.verify:
        parser.error("--output is required unless --verify")
    if args.apply and args.journal is None:
        parser.error("--apply requires --journal (retain it for every restart)")
    try:
        sidecar = load_sidecar(args.studies)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    credentials = json.loads(args.credentials.read_text())
    api = StudyApi(
        args.base_url, {key: credentials[key] for key in ("email", "password")}, args.workspace
    )
    try:
        if args.verify:
            print(json.dumps(verify_studies(api, sidecar)))
        corpus_runs = resolve_corpus_runs(api, sidecar, manifest_run_keys(args.studies, sidecar))
        if args.verify:
            aligned = verify_clock_alignments(api, corpus_runs)
            print(json.dumps({"clock_alignments": aligned}))
            return
        plan = build_study_plan(sidecar, corpus_runs, load_catalog(api))
        declarations = plan_clock_alignments(api, corpus_runs)
        identity = {
            "base_url": api.base_url,
            "workspace_id": api.workspace_id,
            "principal_id": api.principal_id,
            "plan_digest": canonical_digest(plan, ASCII_COMPACT),
            "mode": "studies",
        }
        output = {**identity, "studies": plan, "clock_alignments": declarations}
        args.output.write_text(json.dumps(output, indent=2) + "\n")
        if args.apply:
            journal = Journal(args.journal, identity)
            apply_clock_alignments(api, declarations, journal)
            apply_study_plan(api, plan, journal)
            print(json.dumps(verify_studies(api, sidecar)))
            aligned = verify_clock_alignments(api, corpus_runs)
            print(json.dumps({"clock_alignments": aligned}))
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
