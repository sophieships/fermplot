"""Shared screening fixtures for guarded integration suites."""

import json
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core import capabilities
from app.core.auth import require_auth
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import (
    DEVELOPER_USER_ID,
    DEVELOPMENT_SANDBOX_ID,
)
from app.main import app
from app.models.domain import (
    Experiment,
    ExperimentDesignUnit,
    MeasurementType,
    Run,
    Sample,
    Unit,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.workers.screening import ScreeningImportWorker

WORKSPACE = DEVELOPMENT_SANDBOX_ID


@pytest.fixture
def screening(guarded_database, monkeypatch, tmp_path):
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_SCREENING_ENABLED", "true")
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(
        capabilities, "IMPLEMENTED_CAPABILITIES", frozenset({"planning", "screening"})
    )
    monkeypatch.setenv("COMMAND_LOCK_TIMEOUT_MS", "500")
    monkeypatch.setenv("COMMAND_STATEMENT_TIMEOUT_MS", "5000")
    import app.services.upload_storage as upload_storage

    monkeypatch.setattr(upload_storage, "DEFAULT_UPLOAD_STORAGE_DIR", tmp_path)
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        unit = Unit(
            id=uuid4(), symbol="AU-screening", name="screening absorbance", unit_type="test"
        )
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(),
            code="screening_absorbance",
            name="Screening absorbance",
            data_type="numeric",
            default_unit_id=unit.id,
            is_active=True,
            is_reviewed=True,
            current_version=1,
        )
        db.add(metric)
        db.commit()
        catalogue = {"unit_id": unit.id, "metric_id": metric.id}
    actor = Principal(
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        active_workspace=WorkspaceAccess(
            id=WORKSPACE, slug="development-sandbox", name="Sandbox", role="scientist"
        ),
    )
    app.dependency_overrides[require_auth] = lambda: actor
    try:
        with TestClient(app) as client:
            yield client, engine, catalogue
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _wells(count: int, columns: int) -> list[str]:
    return [
        f"{chr(ord('A') + index // columns)}{index % columns + 1:02d}" for index in range(count)
    ]


def _study(engine, *, placements=(), status="planned") -> UUID:
    with Session(engine) as db:
        experiment = Experiment(
            id=uuid4(),
            workspace_id=WORKSPACE,
            name="Screen",
            experiment_type="optimization",
            status=status,
            record_revision=1,
            context_revision=1,
        )
        db.add(experiment)
        db.flush()
        db.add_all(
            ExperimentDesignUnit(
                id=uuid4(),
                workspace_id=WORKSPACE,
                experiment_id=experiment.id,
                position=index + 1,
                placement=placement,
            )
            for index, placement in enumerate(placements)
        )
        db.commit()
        return experiment.id


def _mapping(catalogue, *, mode="culture_endpoint:v1", plate_format="96", column="od", **extra):
    return {
        "mode": mode,
        "plate_format": plate_format,
        "columns": [
            {
                "column": column,
                "measurement_type_id": str(catalogue["metric_id"]),
                "unit_id": str(catalogue["unit_id"]),
            }
        ],
        **extra,
    }


def _preview(client, experiment_id, csv_text, mapping, filename="plate.csv"):
    return client.post(
        f"/api/experiments/{experiment_id}/imports/preview",
        files={"file": (filename, csv_text.encode("utf-8"), "text/csv")},
        data={"mapping": json.dumps(mapping)},
    )


def _commit(client, preview_body, key="screening-commit-01"):
    return client.post(
        f"/api/imports/{preview_body['batch_id']}/commit",
        headers={"Idempotency-Key": key},
        json={
            "mode": preview_body["mode"],
            "manifest_digest": preview_body["manifest_digest"],
            "expected_record_revision": preview_body["expected_record_revision"],
            "expected_context_revision": preview_body["expected_context_revision"],
        },
    )


def _publish(engine) -> object:
    with Session(engine) as db:
        return ScreeningImportWorker(db, worker_id="test-worker").run_once()


def _culture_csv(wells, plate="P1", extra_columns="", extra_values=""):
    header = f"plate_key,well,sample_code,od{extra_columns}\n"
    rows = "".join(
        f"{plate},{well},S-{index},{0.1 + index / 100:.2f}{extra_values}\n"
        for index, well in enumerate(wells)
    )
    return header + rows


def _counts(engine, experiment_id):
    with Session(engine) as db:
        return db.execute(
            text(
                """
                SELECT
                  (SELECT count(*) FROM runs WHERE experiment_id = :e) AS runs,
                  (SELECT count(*) FROM samples s JOIN runs r ON r.id = s.run_id
                     WHERE r.experiment_id = :e) AS samples,
                  (SELECT count(*) FROM assay_results a JOIN runs r ON r.id = a.run_id
                     WHERE r.experiment_id = :e) AS results,
                  (SELECT count(*) FROM acquisitions a JOIN runs r ON r.id = a.run_id
                     WHERE r.experiment_id = :e) AS acquisitions,
                  (SELECT count(*) FROM data_sources d JOIN runs r ON r.id = d.run_id
                     WHERE r.experiment_id = :e) AS sources,
                  (SELECT count(*) FROM experiment_unit_bindings WHERE experiment_id = :e)
                    AS bindings
                """
            ),
            {"e": str(experiment_id)},
        ).mappings().one()


def _sample_assay_study(engine, *, samples=("S-1",)):
    experiment_id = _study(engine, placements=[])
    with Session(engine) as db:
        run = Run(
            id=uuid4(),
            workspace_id=WORKSPACE,
            experiment_id=experiment_id,
            name="Reference culture",
            status="completed",
            execution_kind="vessel",
        )
        db.add(run)
        db.flush()
        db.add_all(
            Sample(id=uuid4(), run_id=run.id, sample_code=code, time_source="manual")
            for code in samples
        )
        db.commit()
        return experiment_id, run.id


def _assay_csv(rows, plate="AP1"):
    header = "sample_id,assay_plate_key,well,technical_replicate_id,od\n"
    return header + "".join(
        f"{sample},{plate},{well},{replicate},{value}\n" for sample, well, replicate, value in rows
    )
