"""Check retained corpus science through public queries and a literal summary cohort."""

import hashlib
import json
from contextlib import contextmanager
from datetime import datetime, timezone
from time import monotonic
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import admission
from app.core.auth import require_auth
from app.core.rate_limit import limiter
from app.db.database import get_db, get_scientific_db, scientific_read_session
from app.main import app
from app.models.domain import (
    AnalysisResult,
    AnalysisRun,
    DataSource,
    ExperimentResponseResult,
    Measurement,
    ResponseJob,
    Run,
    ScientificInputManifest,
    UploadedFile,
)
from app.schemas.prepared_study import PreparedCell
from app.schemas.scientific_specs import ScientificSpecV1
from app.services import experiment_responses
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.services.retained_execution import prepare_scalar_preview
from tests.response_fixtures import _etag, _put_responses, _recompute, _versions
from tests.retained_execution_fixtures import SyntheticAttemptGuard, prepare, publish
from tests.scientific_read_fixtures import establish_scientific_read_fixture
from tests.scientific_regression.edge_effects import (
    prepare_effects_replicates,
    read_censoring_effects,
)
from tests.scientific_regression.records import Identities

_CELL_FIELDS = {
    "response_id",
    "spec_version_id",
    "analysis_run_id",
    "analysis_result_id",
    "input_manifest_id",
    "method",
    "implementation_digest",
    "resolver_implementation_digest",
    "refresh",
    "run_data_revision",
    "catalogue_epoch",
    "plan_registration_id",
    "plan_digest",
    "freshness",
    "freshness_reasons",
    "unavailable_reason",
    "scalar",
    "evidence",
    "latest_job",
}
_ACQUISITION_FIELDS = (
    "id",
    "source_kind",
    "instrument_label",
    "channel_label",
    "technical_replicate_label",
)


@contextmanager
def _client(fixture):
    def ordinary_db():
        with Session(fixture.engine) as db:
            yield db

    def scientific_db():
        with scientific_read_session(fixture.engine) as db:
            yield db

    overrides = dict(app.dependency_overrides)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("FEATURE_PLANNING_ENABLED", "true")
        patch.setattr(admission, "engine", fixture.engine)
        patch.setattr(limiter, "enabled", False)
        app.dependency_overrides.update(
            {
                require_auth: lambda: fixture.actor,
                get_db: ordinary_db,
                get_scientific_db: scientific_db,
            }
        )
        try:
            with TestClient(app) as client:
                yield client
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(overrides)


def _json(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


@contextmanager
def _stored_event_windows():
    validate = experiment_responses.event_window_authoring_issue

    def allow_stored_spec(db, workspace_id, spec, pointer):
        window = spec.selection.window
        if window.kind == "event" and window.event.policy == "unique_event_type:v1":
            return None
        return validate(db, workspace_id, spec, pointer)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(experiment_responses, "event_window_authoring_issue", allow_stored_spec)
        yield


def _study(client, name, bindings, specs, refusals):
    created = _json(
        client.post(
            "/api/experiments",
            json={"name": name, "experiment_type": "optimization"},
            headers={"Idempotency-Key": str(uuid4())},
        ),
        201,
    )
    experiment_id = UUID(created["result"]["id"])
    _json(
        client.post(
            f"/api/experiments/{experiment_id}/runs",
            json={"bindings": bindings},
            headers={"Idempotency-Key": str(uuid4()), "If-Match": _etag(client, experiment_id)},
        )
    )
    with _stored_event_windows():
        _json(
            _put_responses(
                client,
                experiment_id,
                {
                    "responses": [
                        {
                            "label": key,
                            "position": index,
                            "is_primary": index == 1,
                            "objective": "maximize",
                            "spec": spec.model_dump(mode="json"),
                        }
                        for index, (key, spec) in enumerate(specs.items(), 1)
                    ]
                },
            )
        )
    versions = _versions(client, experiment_id)
    assert set(versions) == set(specs)
    admission_refusals = {}
    for key, code in refusals.items():
        response = _recompute(
            client,
            experiment_id,
            {
                "run_ids": [binding["run_id"] for binding in bindings],
                "spec_version_ids": [versions[key]["active_spec"]["id"]],
            },
        )
        refused = _json(response, 409)
        assert refused == {
            "detail": {
                "code": "selection_ineligible",
                "error_total": 1,
                "errors": [{"pointer": "/spec_version_ids/0", "code": code}],
            }
        }
        admission_refusals[key] = {"status": response.status_code, **refused}
    _json(
        _recompute(
            client,
            experiment_id,
            {
                "run_ids": [binding["run_id"] for binding in bindings],
                "spec_version_ids": [
                    version["active_spec"]["id"]
                    for key, version in versions.items()
                    if key not in refusals
                ],
            },
        ),
        202,
    )
    return experiment_id, versions, admission_refusals


def _link_publications(fixture, experiment_id, versions, runs, plan_id):
    """Attach real retained executions using the existing response fixture pointer pattern."""
    with Session(fixture.engine) as db:
        jobs = list(
            db.scalars(
                select(ResponseJob).where(
                    ResponseJob.experiment_id == experiment_id,
                )
            )
        )
        by_pair = {(job.run_id, job.spec_version_id): job for job in jobs}
        assert len(by_pair) == len(jobs)
        for run_id, publications in runs.items():
            for key, publication in publications.items():
                version = versions[key]["active_spec"]
                job = by_pair[run_id, UUID(version["id"])]
                db.add(
                    ExperimentResponseResult(
                        workspace_id=job.workspace_id,
                        experiment_id=experiment_id,
                        response_id=job.response_id,
                        run_id=run_id,
                        spec_version_id=job.spec_version_id,
                        spec_version=version["version"],
                        analysis_run_id=publication.execution_id,
                        analysis_result_id=publication.result_id,
                        input_manifest_id=publication.manifest_id,
                        job_id=job.id,
                        method=job.method,
                        implementation_digest=job.implementation_digest,
                        run_data_revision=publication.run_revision,
                        catalogue_epoch=publication.catalog_epoch,
                        plan_registration_id=plan_id,
                        plan_digest=job.plan_digest,
                    )
                )
        db.commit()


def _scalar(value, identities):
    value = dict(value)
    value.pop("implementation_digest")
    value["origin_ids"] = [json.loads(origin) for origin in value["origin_ids"]]
    return identities.canonical(value)


def _expected_evidence(context):
    output = context["spec"]["output"]
    acquisition = context["acquisition"]
    return {
        "output": output,
        "output_unit": next(
            (unit for unit in context["units"] if unit["id"] == output["unit_id"]), None
        ),
        "acquisition": None
        if acquisition is None
        else {key: acquisition[key] for key in _ACQUISITION_FIELDS},
        "metric_id": context["metric"]["id"],
        "metric_name": context["metric"]["name"],
        "window": context["window"],
        "selected_count": context["selected_count"],
        "resolver_exclusions": context["resolver_exclusions"],
        **(
            {"censoring_bounds": context["censoring_bounds"]}
            if "censoring_bounds" in context
            else {}
        ),
        **({"rate": context["rate"]} if "rate" in context else {}),
    }


def _cell(cell, publication, context, expected, identities, version, plan_id):
    assert set(cell) - {"rate_interval"} == _CELL_FIELDS
    fit = context["result"].get("fit")
    assert ("rate_interval" in cell) == (fit is not None)
    if fit is not None:
        low, high = cell["rate_interval"]["interval_low"], cell["rate_interval"]["interval_high"]
        if fit["standard_error"] is None:
            assert low is None and high is None
        else:
            assert low <= context["result"]["value"] <= high
    assert cell["response_id"] == version["id"]
    assert cell["spec_version_id"] == version["active_spec"]["id"]
    assert cell["analysis_run_id"] == str(publication.execution_id)
    assert cell["analysis_result_id"] == str(publication.result_id)
    assert cell["input_manifest_id"] == str(publication.manifest_id)
    assert cell["run_data_revision"] == publication.run_revision
    assert cell["catalogue_epoch"] == str(publication.catalog_epoch)
    assert cell["method"] == context["result"]["method"]
    assert cell["implementation_digest"] == context["result"]["implementation_digest"]
    assert cell["resolver_implementation_digest"] == context["resolver_implementation_digest"]
    assert cell["refresh"]["status"] == "current"
    assert cell["refresh"]["job_id"] == cell["latest_job"]["id"]
    assert len(cell["refresh"]["dependency_digest"]) == 64
    assert cell["plan_registration_id"] == str(plan_id)
    assert cell["plan_digest"] == context["plan"]["plan_digest"]
    assert cell["freshness"] == "current"
    assert cell["freshness_reasons"] == []
    assert cell["unavailable_reason"] is None
    assert cell["latest_job"]["spec_version_id"] == version["active_spec"]["id"]
    assert cell["scalar"] == context["result"]
    scalar = _scalar(cell["scalar"], identities)
    assert scalar == expected["result"]
    assert cell["evidence"] == _expected_evidence(context)
    evidence = {key: value for key, value in cell["evidence"].items() if key != "metric_name"}
    return {
        "freshness": cell["freshness"],
        "freshness_reasons": cell["freshness_reasons"],
        "unavailable_reason": cell["unavailable_reason"],
        "scalar": scalar,
        "evidence": identities.canonical(evidence),
    }


def _queries(client, experiment_id, run_id, versions, refusals):
    response_ids = [version["id"] for version in versions.values()]
    selection = {
        "experiment_id": str(experiment_id),
        "run_ids": [str(run_id)],
        "response_ids": response_ids,
    }
    matrix_response = client.get(
        f"/api/experiments/{experiment_id}/matrix",
        params=[("run_ids", str(run_id)), *[("response_ids", key) for key in response_ids]],
    )
    matrix = _json(matrix_response)
    typed = _json(client.post("/api/scientific-queries", json={"kind": "responses", **selection}))
    table = _json(client.post("/api/scientific-queries", json={"kind": "table", **selection}))
    assert matrix_response.headers["cache-control"] == "private, no-store"
    assert table["matrix"] == matrix
    for key in ("responses", "specs", "totals", "cohort_complete", "over_capacity"):
        assert typed[key] == matrix[key]
    assert matrix["cohort_complete"] and not matrix["over_capacity"]
    assert matrix["resolved_run_ids"] == [str(run_id)]
    assert matrix["totals"]["runs"] == matrix["totals"]["home_runs"] == 1
    assert matrix["totals"]["references"] == 0
    assert len(matrix["rows"]) == len(typed["rows"]) == 1
    assert matrix["rows"][0]["id"] == typed["rows"][0]["id"] == str(run_id)
    assert matrix["rows"][0]["cells"] == typed["rows"][0]["cells"]
    recompute = (
        None
        if not refusals
        else {
            "operation": "experiment.responses.recompute",
            "method": "POST",
            "path": f"/api/experiments/{experiment_id}/responses/recompute",
            "required_role": "scientist",
            "run_ids": [str(run_id)],
            "spec_version_ids": [versions[key]["active_spec"]["id"] for key in refusals],
        }
    )
    assert typed["recompute"] == table["recompute"] == recompute
    cells = {cell["response_id"]: cell for cell in matrix["rows"][0]["cells"]}
    assert len(cells) == len(versions) and set(cells) == set(response_ids)
    for spec in matrix["specs"]:
        version = next(item for item in versions.values() if item["id"] == spec["response_id"])
        assert spec["spec"] == version["active_spec"]["spec"]
        assert spec["spec_digest"] == version["active_spec"]["spec_digest"]
    return matrix, cells


def _durable_counts(fixture):
    with Session(fixture.engine) as db:
        return tuple(
            db.scalar(select(func.count()).select_from(model))
            for model in (
                AnalysisRun,
                AnalysisResult,
                ScientificInputManifest,
                ExperimentResponseResult,
            )
        )


def _preview(fixture, spec, context, identities):
    before = _durable_counts(fixture)
    preview, _sources = prepare_scalar_preview(
        fixture.engine,
        fixture.actor,
        fixture.run_id,
        spec,
        SyntheticAttemptGuard(),
        catalogue_plan=fixture.plan,
        storage_root=fixture.root,
        deadline_monotonic=monotonic() + 30,
    )
    assert preview.model_dump(mode="json") == {
        key: value for key, value in context.items() if key != "reservation_id"
    }
    assert _durable_counts(fixture) == before
    return _scalar(preview.result.model_dump(mode="json"), identities)


def _display_invariance(
    client, fixture, experiment_id, versions, matrix, spec, context, identities
):
    counts = []
    for budget in (4, 2000):
        displayed = _json(
            client.post(
                "/api/scientific-queries",
                json={
                    "kind": "series",
                    "series_representation": "acquisition-v1",
                    "run_ids": [str(fixture.run_id)],
                    "metric_ids": [str(spec.input.metric_id)],
                    "point_budget": budget,
                    "quality": list(spec.selection.quality),
                },
            )
        )
        assert displayed["point_budget"] == budget
        assert displayed["discovered_series"] == 1
        assert displayed["original_point_count"] == 193
        assert displayed["retained_point_count"] <= budget
        counts.append(displayed["retained_point_count"])
        assert _queries(client, experiment_id, fixture.run_id, versions, {})[0] == matrix
        assert _preview(fixture, spec, context, identities) == _scalar(
            context["result"], identities
        )
    assert counts == [4, 193]
    return {"point_budgets": [4, 2000], "retained_points": counts, "original_points": 193}


def _literal_runs(fixture):
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with Session(fixture.engine) as db:
        runs = {
            key: Run(
                id=uuid4(),
                workspace_id=fixture.actor.active_workspace.id,
                name=f"Summary literal {key}",
                status="completed",
                origin_ts_utc=origin,
                origin_kind="declared",
            )
            for key in ("low", "high", "blank", "uncomputed")
        }
        db.add_all(runs.values())
        db.flush()
        for key, value in (("low", 2.0), ("high", 6.0)):
            db.add(
                Measurement(
                    id=uuid4(),
                    workspace_id=fixture.actor.active_workspace.id,
                    run_id=runs[key].id,
                    measurement_type_id=fixture.metric_ids["product_concentration"],
                    measurement_type_version=1,
                    unit_id=fixture.unit_ids["g/L"],
                    time_hours=0.0,
                    ts_utc=origin,
                    value_numeric=value,
                    quality="good",
                )
            )
        db.flush()
        establish_scientific_read_fixture(db, run_ids=[runs[key].id for key in ("low", "high")])
        for key, value in (("low", 2), ("high", 6)):
            source = db.scalar(select(DataSource).where(DataSource.run_id == runs[key].id))
            path = fixture.root / "readback-literals" / f"{key}.txt"
            path.parent.mkdir(exist_ok=True)
            path.write_text(f"Explicit manual scalar fixture: {value} g/L at 0 hours.\n")
            uploaded = UploadedFile(
                id=uuid4(),
                workspace_id=fixture.actor.active_workspace.id,
                filename=path.name,
                file_path=str(path.relative_to(fixture.root)),
                file_size=path.stat().st_size,
            )
            db.add(uploaded)
            db.flush()
            source.uploaded_file_id = uploaded.id
            source.checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        db.commit()
        return {key: run.id for key, run in runs.items()}


def _summary(client, fixture, plan_id):
    runs = _literal_runs(fixture)
    spec = ScientificSpecV1.model_validate(
        {
            "input": {
                "metric_id": fixture.metric_ids["product_concentration"],
                "source_kind": "measurements",
            },
            "calculation": {"method": "max:v1"},
            "output": {"unit_id": fixture.unit_ids["g/L"]},
        }
    )
    experiment_id, versions, _refusals = _study(
        client,
        "Independent literal summary",
        [
            {
                "run_id": str(run_id),
                "unit": {
                    "sample_role": "blank" if key == "blank" else "treatment",
                    "block_label": "A",
                },
            }
            for key, run_id in runs.items()
        ],
        {"literal-max": spec},
        {},
    )
    publications = {}
    for key, value in (("low", 2.0), ("high", 6.0)):
        literal = SimpleNamespace(**{**vars(fixture), "run_id": runs[key], "spec": spec})
        prepared, guard = prepare(literal)
        assert prepared.context.result.outcome.value == "value"
        assert prepared.context.result.value == value
        assert prepared.context.result.accounting.included == 1
        publications[runs[key]] = {"literal-max": publish(literal, prepared, guard)}
    _link_publications(fixture, experiment_id, versions, publications, plan_id)
    summary = _json(client.get(f"/api/experiments/{experiment_id}/summary"))
    assert {row["id"] for row in summary["runs"]} == {str(run_id) for run_id in runs.values()}
    assert summary["totals"]["runs"] == summary["totals"]["home_runs"] == 4
    assert summary["totals"]["references"] == 0
    assert len(summary["responses"]) == 1
    response = summary["responses"][0]
    assert response["candidate_count"] == 4 and response["eligible_count"] == 2
    assert response["exclusions"] == {"blank": 1, "uncomputed": 1}
    assert len(response["blocks"]) == 1
    block = response["blocks"][0]
    assert block["block_label"] == "A" and block["candidate_count"] == 4
    assert block["exclusions"] == response["exclusions"]
    assert block["statistics"] == {
        "run_count": 2,
        "minimum": 2.0,
        "median": 4.0,
        "maximum": 6.0,
        "mean": 4.0,
    }
    assert block["roles"] == [
        {"sample_role": "treatment", "statistics": block["statistics"]},
        {
            "sample_role": "control",
            "statistics": {
                "run_count": 0,
                "minimum": None,
                "median": None,
                "maximum": None,
                "mean": None,
            },
        },
    ]
    assert block["range_counts"] is None and response["factor"] is None
    assert [
        (member["run_id"], member["value"], member["rank"], member["score"])
        for member in response["members"]
    ] == [
        (str(runs["high"]), 6.0, 1, "6.0"),
        (str(runs["low"]), 2.0, 2, "2.0"),
    ]
    identities = Identities()
    for key, run_id in runs.items():
        identities.add(run_id, f"literal:{key}")
    for member in response["members"]:
        publication = publications[UUID(member["run_id"])]["literal-max"]
        assert member["analysis_run_id"] == str(publication.execution_id)
        assert member["analysis_result_id"] == str(publication.result_id)
        assert member["input_manifest_id"] == str(publication.manifest_id)
    paged = _json(client.get(f"/api/experiments/{experiment_id}/summary", params={"limit": 1}))
    assert paged["responses"][0]["members"] == response["members"][:1]
    for key in ("candidate_count", "eligible_count", "exclusions", "blocks"):
        assert paged["responses"][0][key] == response[key]
    return identities.canonical(
        {
            "fixture": "manual-literals-not-csv-ingestion",
            "run_roles": {
                f"literal:{key}": "blank" if key == "blank" else "treatment" for key in runs
            },
            "candidate_count": response["candidate_count"],
            "eligible_count": response["eligible_count"],
            "exclusions": response["exclusions"],
            "blocks": response["blocks"],
            "members": [
                {key: member[key] for key in ("run_id", "value", "rank", "score")}
                for member in response["members"]
            ],
            "page_limit": 1,
            "page_preserves_denominator": True,
        }
    )


def readback(fixture, case, publications, actual) -> dict:
    """Return public-read science, asserting parity with the case's retained baseline."""
    from tests.scientific_regression.runner import identities_for, response_spec

    assert set(publications) == set(actual["responses"]) == {item.key for item in case.responses}
    identities = identities_for(fixture, case)
    specs = {response.key: response_spec(fixture, response) for response in case.responses}
    refusals = {"unit-incompatible": "output_conversion_not_approved"}
    if case.key != "edge-contracts":
        refusals = {}
    with Session(fixture.engine) as db:
        registration, report = register_pilot_plan(
            db,
            plan=fixture.plan,
            operator="Synthetic regression readback fixture",
            activate=True,
        )
        assert report["ready"], report
        plan_id = registration.id
        contexts = {
            key: db.get(ScientificInputManifest, publication.manifest_id).context
            for key, publication in publications.items()
        }
        db.commit()
    with _client(fixture) as client:
        experiment_id, versions, admission_refusals = _study(
            client,
            f"Corpus readback {case.key}",
            [
                {
                    "run_id": str(fixture.run_id),
                    "unit": {
                        "sample_role": "treatment",
                        **({"replicate_kind": "independent"} if case.kind == "censoring" else {}),
                    },
                }
            ],
            specs,
            refusals,
        )
        admitted = {
            key: publication for key, publication in publications.items() if key not in refusals
        }
        _link_publications(fixture, experiment_id, versions, {fixture.run_id: admitted}, plan_id)
        matrix, cells = _queries(client, experiment_id, fixture.run_id, versions, refusals)
        reads = {
            "representations": ["matrix", "responses-query", "table-query"],
            "responses": {
                key: _cell(
                    cells[version["id"]],
                    publications[key],
                    contexts[key],
                    actual["responses"][key],
                    identities,
                    version,
                    plan_id,
                )
                for key, version in versions.items()
                if key not in refusals
            },
        }
        for key in refusals:
            cell = cells[versions[key]["id"]]
            assert cell == PreparedCell(
                response_id=UUID(versions[key]["id"]),
                freshness="uncomputed",
                resolver_implementation_digest=None,
                refresh=None,
            ).model_dump(mode="json")
            reads["responses"][key] = {
                "admission_refusal": admission_refusals[key],
                "freshness": cell["freshness"],
                "scalar": cell["scalar"],
                "evidence": cell["evidence"],
            }
        preview_keys = [
            key
            for key, spec in specs.items()
            if key == case.responses[0].key
            or key in refusals
            or spec.selection.window.kind in {"phase", "event"}
        ]
        reads["preview"] = {
            key: _preview(fixture, specs[key], contexts[key], identities) for key in preview_keys
        }
        if case.kind == "censoring":
            replicates = prepare_effects_replicates(client, fixture, experiment_id, versions, specs)
            _link_publications(fixture, experiment_id, versions, replicates, plan_id)
            reads["effects"] = identities.canonical(
                read_censoring_effects(client, experiment_id, versions)
            )
        if case.key == "preview-0001":
            reads["display_invariance"] = _display_invariance(
                client,
                fixture,
                experiment_id,
                versions,
                matrix,
                specs["temperature-offset-min"],
                contexts["temperature-offset-min"],
                identities,
            )
            reads["summary"] = _summary(client, fixture, plan_id)
            assert _queries(client, experiment_id, fixture.run_id, versions, {})[0] == matrix
        return reads
