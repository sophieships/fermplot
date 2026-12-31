"""Lab entry, preparation and authenticated replay for retained balance tests."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import ARTIFACT_V1, canonical_digest
from app.core.layout_profile.grammar import canonical_json
from app.models.analysis_conventions import AnalysisConventionVersion
from app.models.domain import (
    MeasurementType,
    Run,
    ScientificInputManifest,
    ScientificManifestChunk,
    ScientificManifestSource,
    Unit,
)
from app.schemas.catalogue_readiness import PilotMetricApproval
from app.services.pilot_catalogue_plans import register_pilot_plan
from tests.ingestion_job_fixtures import ingestion_job_loop
from tests.layout_profile_fixtures import HOURS, document
from tests.layout_profile_fixtures import value as value_column
from tests.response_fixtures import _experiment_with_runs
from tests.retained_execution_fixtures import refresh_fixture_plan
from tests.retained_replay import replay_retained_balance
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _approved_revision, _promote, _staged, metric_rule


@pytest.fixture
def lab(source_preview_worker, scalar_fixture, api_client, monkeypatch):
    fixture = scalar_fixture
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(fixture.root))
    client = api_client(principal=fixture.actor)
    experiment, (run_id,), _ = _experiment_with_runs(client, fixture.engine, runs=1)
    with Session(fixture.engine) as db:
        run = db.get_one(Run, run_id)
        run.origin_kind = "declared"
        run.origin_ts_utc = datetime(2026, 1, 1, tzinfo=UTC)
        units = dict(db.execute(select(Unit.symbol, Unit.id)).all())
        metrics = {}
        for code, unit in [
            ("glucose", "g/L"),
            ("lactate_conc", "g/L"),
            ("ammonia_conc", "g/L"),
            ("sampled_volume", "L"),
            ("vessel_weight", "g"),
            ("vessel_volume", "L"),
            ("broth_density", "g/L"),
            ("feed_volume_rate_per_liter", "L/(h·L)"),
            ("airflow_lpm", "mol/h"),
            ("o2_percent", "%"),
            ("co2_percent", "%"),
            ("o2_uptake_total", "g"),
            ("co2_release_total", "g"),
        ]:
            metric = db.scalars(select(MeasurementType).where(MeasurementType.code == code)).one()
            metric.default_unit_id = units[unit]
            metric.is_reviewed = True
            metrics[code] = (metric.id, units[unit])
        db.commit()

    return SimpleNamespace(
        client=client,
        fixture=fixture,
        run=run_id,
        experiment=experiment,
        url=f"/api/runs/{run_id}",
        metrics=metrics,
        units=units,
    )


def _activate(lab, repeat_limit=None, *, unapproved=(), adopting=(), extra_source_units=None):
    with Session(lab.fixture.engine) as db:
        plan = refresh_fixture_plan(db, lab.fixture.plan)
        approvals = [
            PilotMetricApproval(
                metric_id=metric,
                canonical_unit_id=unit,
                absent_unit="adopt_canonical" if code in adopting else "withhold",
                source_unit_ids=[unit, *(extra_source_units or {}).get(code, ())],
                rationale="Explicit test identity",
                repeat_limit=repeat_limit if code == "glucose" else None,
            )
            for code, (metric, unit) in lab.metrics.items()
            if code not in unapproved
        ]
        registration, report = register_pilot_plan(
            db,
            plan=plan.model_copy(update={"metrics": approvals}),
            operator="test operator",
            activate=True,
        )
        assert report["ready"], report["issues"]
        db.commit()
        return registration.id


def _upload(lab, name, rows, *, file_kind="assay", layout=None):
    data = {"run_id": str(lab.run), "file_kind": file_kind}
    if layout is not None:
        data["layout_profile"] = canonical_json(layout)
    reply = lab.client.post(
        "/api/upload",
        headers=keyed({}),
        data=data,
        files={"file": (name, rows.encode(), "text/csv")},
    )
    assert reply.status_code == 202, reply.text
    return _ingested(lab, reply.json()["job_id"])


def _ingested(lab, job_id):
    assert ingestion_job_loop(lab.fixture.engine).run_once()
    job = lab.client.get(f"/api/ingestions/{job_id}")
    assert job.status_code == 200, job.text
    assert job.json()["status"] == "completed", job.text
    return job.json()["data_source_id"]


def _online(lab, name, readings, columns, **profile_fields):
    headers = ["Time (h)", *columns]
    csv = (",".join(headers) + "\n" + readings).encode()
    layout = document(headers, [HOURS, *(value_column() for _ in columns)])
    rules = {header: metric_rule(*metric) for header, metric in columns.items()}
    staged = _staged(lab.client, {}, name, csv)
    profile_id, revision = _approved_revision(
        lab.client, {}, staged, layout, channels=rules, name=name, **profile_fields
    )
    response = _promote(lab.client, {}, staged, str(lab.run), source_profile_revision_id=revision)
    assert response.status_code == 202, response.text
    source = _ingested(lab, response.json()["job_id"])
    aligned = lab.client.put(
        f"/api/data-sources/{source}/clock-alignment", headers=keyed({}), json={"kind": "run_zero"}
    )
    assert aligned.status_code == 200, aligned.text
    return source, profile_id, layout, rules


def _probe(lab, name="probe.csv", readings="0,2\n10,1.9\n20,1.8\n", **profile_fields):
    source = _online(
        lab, name, readings, {"Vessel Volume (L)": ("vessel_volume", "L")}, **profile_fields
    )
    _declare_probe(lab)
    return source


def _declare_probe(lab, **fields):
    body = {
        "source": "measured",
        "metric_id": str(lab.metrics["vessel_volume"][0]),
        "reading": "ungassed_volume",
    }
    response = lab.client.put(lab.url + "/volume-source", headers=keyed({}), json=body | fields)
    assert response.status_code == 200, response.text


def _post_preview(lab, spec):
    return lab.client.post(
        f"/api/experiments/{lab.experiment}/responses/preview",
        json={"run_id": str(lab.run), "spec": spec},
    )


def _retain_graph(lab, prepared):
    context = prepared.context
    with Session(lab.fixture.engine) as db:
        db.add(
            ScientificInputManifest(
                id=prepared.manifest_id,
                workspace_id=context.workspace_id,
                run_id=context.run_id,
                schema_version=2,
                root_sha256=prepared.root_sha256,
                context=context.model_dump(mode="json"),
                observed_count=context.selected_count,
                chunk_count=len(prepared.chunks),
                chunk_bytes=sum(chunk.byte_length for chunk in prepared.chunks),
                source_count=len(prepared.sources),
            )
        )
        db.flush()
        db.add_all(prepared.acquisitions)
        db.add_all(
            [
                ScientificManifestChunk(
                    manifest_id=prepared.manifest_id,
                    workspace_id=context.workspace_id,
                    **chunk.model_dump(exclude={"storage_key", "sha256"}),
                )
                for chunk in prepared.chunks
            ]
        )
        db.flush()
        db.add_all(
            [
                ScientificManifestSource(
                    manifest_id=prepared.manifest_id,
                    workspace_id=context.workspace_id,
                    **source.model_dump(),
                )
                for source in prepared.sources
            ]
        )
        db.commit()


def _replay(lab, prepared):
    fixture = lab.fixture
    return replay_retained_balance(
        fixture.engine,
        fixture.actor,
        prepared.manifest_id,
        storage_root=fixture.root,
        checkpoint=lambda: None,
    )


def publish_convention(lab, version, threshold):
    document = {
        "schema_version": 1,
        "confidence_level": 0.95,
        "power": 0.80,
        "repeat_relative_difference": threshold,
    }
    with Session(lab.fixture.engine) as db, db.begin():
        db.add(
            AnalysisConventionVersion(
                version=version,
                document=document,
                document_digest=canonical_digest(document, ARTIFACT_V1),
                reason="Review assay spread",
                actor_name="Reviewer",
            )
        )
