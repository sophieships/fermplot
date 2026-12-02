"""Shared setup for the unit-resolution ingestion tests (#634, #637)."""

import hashlib
import io
import json
from datetime import datetime, timezone
from fractions import Fraction
from uuid import UUID, uuid4

import pytest
from fastapi import Depends
from sqlalchemy import func, select

from app.api.endpoints import upload as upload_endpoint
from app.core.authorization import require_workspace_role
from app.db.database import SessionLocal, engine
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    CommandReceipt,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Role,
    Run,
    ServicePrincipal,
    Unit,
    UploadedFile,
    Workspace,
    WorkspaceMembership,
)
from app.schemas.auth import Principal, WorkspaceAccess
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.catalogue_readiness import catalogue_snapshot, load_bounded_catalogue
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.workers.ingestion import IngestionWorker
from tests.ingestion_job_fixtures import ingestion_job_loop

MICRO_SIGN = "\u00b5"
GREEK_MU = "\u03bc"
INGEST_WORKSPACE_ID = UUID("00000000-0000-4000-8000-0000000000aa")
INGEST_WORKSPACE_SLUG = "ingest-tests"
GAS_UNITS = {
    "airflow_lpm": "mol/h",
    "airflow_setpoint": "mol/h",
    "analyser_sample_flow": "mol/h",
    "ph": "pH",
}


def prepare_catalog() -> None:
    """Seed metrics, give glucose a canonical unit, and add μg/L under it."""
    with SessionLocal() as db:
        seed_metrics(db)
        grams_per_liter = db.query(Unit).filter(Unit.symbol == "g/L").one()
        symbol = f"{GREEK_MU}g/L"
        unit = db.query(Unit).filter(Unit.symbol == symbol).first()
        if unit is None:
            unit = Unit(id=uuid4(), symbol=symbol, name=symbol, unit_type="concentration")
            db.add(unit)
        unit.base_unit_id = grams_per_liter.id
        unit.set_conversion_factor(Fraction(1, 1_000_000))
        glucose = db.query(MeasurementType).filter(MeasurementType.code == "glucose").one()
        glucose.default_unit_id = grams_per_liter.id
        db.commit()


def register_ingest_principal(api_key: str, *, role: str = "admin") -> UUID:
    """Register the API key as a service principal with one active workspace membership."""
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    with SessionLocal() as db:
        if db.get(Workspace, INGEST_WORKSPACE_ID) is None:
            db.add(
                Workspace(id=INGEST_WORKSPACE_ID, slug=INGEST_WORKSPACE_SLUG, name="Ingest Tests")
            )
        if db.query(ServicePrincipal).filter_by(api_key_hash=api_key_hash).first() is None:
            principal = ServicePrincipal(
                id=uuid4(), name=f"ingest-{api_key_hash[:12]}", api_key_hash=api_key_hash
            )
            db.add(principal)
            db.flush()
            db.add(
                WorkspaceMembership(
                    id=uuid4(),
                    workspace_id=INGEST_WORKSPACE_ID,
                    role_id=db.query(Role.id).filter(Role.name == role).scalar(),
                    service_principal_id=principal.id,
                )
            )
        db.commit()
    return INGEST_WORKSPACE_ID


def keyed(headers: dict[str, str], key: str | None = None) -> dict[str, str]:
    """Return ``headers`` with ``key``, or a fresh key, as the command's ``Idempotency-Key``."""
    return {**headers, "Idempotency-Key": key or str(uuid4())}


def authorize_ingest_api_key(monkeypatch, api_key: str, *, role: str = "admin") -> None:
    """Accept ``api_key`` on the API and register its ingest principal."""
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(api_key.encode()).hexdigest())
    register_ingest_principal(api_key, role=role)


def ingest_principal(api_key: str, role: str) -> Principal:
    """Return the registered principal of ``api_key`` as admission builds it."""
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    workspace = WorkspaceAccess(
        id=INGEST_WORKSPACE_ID, slug=INGEST_WORKSPACE_SLUG, name="Ingest Tests", role=role
    )
    with SessionLocal() as db:
        principal = db.query(ServicePrincipal).filter_by(api_key_hash=api_key_hash).one()
        return Principal(
            id=principal.id,
            display_name=principal.name,
            principal_type="service",
            roles=[role],
            workspaces=[workspace],
            active_workspace=workspace,
            credential_type="api_key",
            api_key_hash=api_key_hash,
        )


def seed_failed_source(*codes: str) -> tuple[str, UUID, list[UUID]]:
    """Seed a run and a source whose file is gone, with one dead-lettered job per code."""
    run_id = create_run("Ingestion commands")
    with SessionLocal() as db:
        uploaded = UploadedFile(
            id=uuid4(),
            workspace_id=INGEST_WORKSPACE_ID,
            filename="gone.csv",
            file_path=f"/nonexistent/{uuid4()}.csv",
            file_size=0,
            status="failed",
        )
        db.add(uploaded)
        db.flush()
        source = DataSource(
            id=uuid4(),
            workspace_id=INGEST_WORKSPACE_ID,
            run_id=run_id,
            uploaded_file_id=uploaded.id,
            source_type="csv_upload",
            source_kind="timeseries",
            source_name="gone.csv",
            checksum=f"gone-{uuid4()}",
        )
        db.add(source)
        db.flush()
        jobs = [
            IngestionJob(
                id=uuid4(),
                data_source_id=source.id,
                status="dead_letter",
                current_step="intake",
                step_details={"worker": {"kind": "reprocess"}},
                failure_kind="permanent",
                error_message="Source file not found",
                error_detail={"code": code, "step": "intake", "message": "Source file not found"},
                completed_at=datetime.now(timezone.utc),
            )
            for code in codes
        ]
        db.add_all(jobs)
        db.commit()
        return run_id, source.id, [job.id for job in jobs]


def membership_removed_after_admission(role: str):
    """Return an admission dependency that deactivates the caller's membership once admitted."""
    admitted = require_workspace_role(role)

    def dependency(actor: Principal = Depends(admitted)) -> Principal:
        with SessionLocal() as db:
            db.query(WorkspaceMembership).filter(
                WorkspaceMembership.workspace_id == INGEST_WORKSPACE_ID,
                WorkspaceMembership.service_principal_id == actor.id,
            ).update({"is_active": False})
            db.commit()
        return actor

    return dependency


def register_scientist_key(monkeypatch) -> tuple[str, str]:
    """Register a fresh API key as a scientist in the ingest workspace; return it and its name."""
    api_key = f"curation-scientist-{uuid4()}"
    authorize_ingest_api_key(monkeypatch, api_key, role="scientist")
    api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()
    with SessionLocal() as db:
        name = db.query(ServicePrincipal.name).filter_by(api_key_hash=api_key_hash).scalar()
    return api_key, name


def create_run(name: str) -> str:
    with SessionLocal() as db:
        run = Run(
            workspace_id=INGEST_WORKSPACE_ID,
            name=name,
            status="completed",
            timezone="UTC",
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return str(run.id)


def upload(client, api_key, filename, csv_content, run_id, *, file_kind=None):
    data = {"timezone": "UTC", "run_id": run_id}
    if file_kind is not None:
        data["file_kind"] = file_kind
    files = {"file": (filename, io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
    return client.post(
        "/api/upload",
        data=data,
        files=files,
        headers=keyed({"X-Api-Key": api_key}),
    )


def ingest(client, api_key, filename, csv_content, run_id, *, file_kind=None) -> dict:
    """Upload one file, run the worker once, and return the public job detail."""
    response = upload(client, api_key, filename, csv_content, run_id, file_kind=file_kind)
    assert response.status_code == 202, response.text
    payload = response.json()
    assert ingestion_job_loop(engine).run_once()
    detail = client.get(
        f"/api/ingestions/{payload['job_id']}",
        headers={"X-Api-Key": api_key},
    )
    assert detail.status_code == 200, detail.text
    return detail.json()


def remap_command_counts(source_id) -> tuple[int, int]:
    """Return the source job count and the command receipt count."""
    with SessionLocal() as db:
        return (
            db.query(IngestionJob).filter(IngestionJob.data_source_id == source_id).count(),
            db.query(CommandReceipt).count(),
        )


def run_ingestion_worker() -> IngestionJob | None:
    """Run the next ingestion job with the test database session."""
    with SessionLocal() as db:
        return IngestionWorker(db, heartbeat_session_factory=None).run_once()


def choose_mapping_and_reprocess(client, api_key, run_id, column, data_source_id, body) -> None:
    """Confirm a mapping edit and reprocess the source through the worker."""
    headers = keyed({"X-Api-Key": api_key})
    response = client.patch(
        f"/api/metric-mappings/{mapping_for(run_id, column).id}",
        json={**body, "confirm": True},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    reprocess_ingestion(client, api_key, data_source_id)


def reprocess_ingestion(client, api_key, data_source_id) -> None:
    """Queue a public reprocess and require the worker to complete it."""
    response = client.post(
        f"/api/ingestions/{data_source_id}/reprocess", headers=keyed({"X-Api-Key": api_key})
    )
    assert response.status_code in {200, 202}, response.text
    job = run_ingestion_worker()
    assert job is not None and job.status == "completed", job


def seen_channel(data_source_id: str | UUID, column_name: str) -> dict[str, str | None]:
    """Return the metric and unit the quality listing gives a column's points.

    A value edit sends both back.
    """
    with SessionLocal() as db:
        metric_id, unit = db.execute(
            select(
                MeasurementChannel.measurement_type_id,
                func.coalesce(Unit.symbol, MeasurementChannel.unit_symbol),
            )
            .outerjoin(Unit, Unit.id == MeasurementChannel.unit_id)
            .where(
                MeasurementChannel.data_source_id == UUID(str(data_source_id)),
                MeasurementChannel.column_name == column_name,
            )
        ).first()
    return {"measurement_type_id": str(metric_id), "unit": unit}


def mapping_for(run_id: str, column_name: str) -> MetricMapping:
    with SessionLocal() as db:
        return (
            db.query(MetricMapping)
            .join(DataSource, MetricMapping.data_source_id == DataSource.id)
            .filter(DataSource.run_id == run_id, MetricMapping.column_name == column_name)
            .one()
        )


def unit_evidence(row: MeasurementNormalized) -> dict:
    """Return the scientific unit evidence a normalized row records."""
    assert row.norm_metadata is not None
    return row.norm_metadata["scientific_unit_evidence"]


def normalized_rows(run_id: str, column_name: str) -> list[MeasurementNormalized]:
    with SessionLocal() as db:
        return (
            db.query(MeasurementNormalized)
            .join(MeasurementRaw, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id)
            .join(DataSource, MeasurementNormalized.data_source_id == DataSource.id)
            .filter(DataSource.run_id == run_id, MeasurementRaw.column_name == column_name)
            .order_by(MeasurementRaw.row_index)
            .all()
        )


def curated_codes(run_id: str) -> set[str]:
    with SessionLocal() as db:
        rows = (
            db.query(MeasurementType.code)
            .join(Measurement, Measurement.measurement_type_id == MeasurementType.id)
            .filter(Measurement.run_id == run_id)
            .distinct()
            .all()
        )
        return {code for (code,) in rows}


def stored_unit_values(run_id: str, code: str) -> tuple[set[str], list[float]]:
    """Return the stored units and values for a curated metric, in time order."""
    with SessionLocal() as db:
        rows = db.execute(
            select(Unit.symbol, Measurement.value_numeric)
            .join(MeasurementType, MeasurementType.id == Measurement.measurement_type_id)
            .join(Unit, Unit.id == Measurement.unit_id)
            .where(Measurement.run_id == UUID(run_id), MeasurementType.code == code)
            .order_by(Measurement.time_hours)
        ).all()
    return {symbol for symbol, _ in rows}, [number for _, number in rows]


def prepare_ingest_env(monkeypatch, tmp_path) -> str:
    """Set an API key, isolate the upload directory, seed the catalog, and return the key."""
    api_key = "test-unit-resolution-key"
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(api_key.encode()).hexdigest())
    monkeypatch.setattr(upload_endpoint, "UPLOAD_STORAGE_DIR", tmp_path)
    tmp_path.mkdir(exist_ok=True)
    prepare_catalog()
    register_ingest_principal(api_key)
    return api_key


@pytest.fixture
def gas_flow_ingest_env(requires_postgres, monkeypatch, tmp_path):
    api_key = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units(GAS_UNITS)
    return api_key


def adopt_default_units(units: dict[str, str]) -> None:
    """Give each metric code the default unit whose symbol ``units`` names."""
    with SessionLocal() as db:
        ids = {unit.symbol: unit.id for unit in db.query(Unit).all()}
        for code, symbol in units.items():
            metric = db.query(MeasurementType).filter(MeasurementType.code == code).one()
            metric.default_unit_id = ids[symbol]
        db.commit()


def activate_ph_plan(absent_unit: str) -> None:
    """Activate a plan approving pH alone with ``absent_unit``; pH must be reviewed, with a unit."""
    with SessionLocal() as db:
        catalogue = load_bounded_catalogue(db)
        metrics, *_ = catalogue
        ph = next(metric for metric in metrics if metric.code == "ph")
        plan = PilotCataloguePlan(
            schema_version=2,
            expected_catalogue_digest=catalogue_snapshot(*catalogue)["catalogue_digest"],
            reviewer="Synthetic absent-unit fixture",
            reviewed_at=datetime.now(timezone.utc),
            metrics=[
                {
                    "metric_id": ph.id,
                    "canonical_unit_id": ph.default_unit_id,
                    "absent_unit": absent_unit,
                    "source_unit_ids": [ph.default_unit_id],
                    "rationale": "pH is its own scale; a pH column has no other unit",
                }
            ],
        )
        register_pilot_plan(db, plan=plan, operator="absent unit test", activate=True)
        db.commit()


def seed_mapping(**fields) -> UUID:
    """Seed one unconfirmed fuzzy mapping of a glucose column to od_600 on a fresh run."""
    run_id = UUID(create_run("mapping writes"))
    with SessionLocal() as db:
        source = DataSource(
            id=uuid4(),
            workspace_id=db.get(Run, run_id).workspace_id,
            run_id=run_id,
            source_type="csv_upload",
            source_name="mapping.csv",
        )
        db.add(source)
        db.flush()
        od_600 = db.query(MeasurementType.id).filter(MeasurementType.code == "od_600").scalar()
        values = {
            "column_name": "Glucose (g/L)",
            "measurement_type_id": od_600,
            "unit_id": None,
            "unit_resolution": "absent",
            "unit_symbol_raw": "g/L",
            "resolution_method": "fuzzy",
            "confidence": 60.0,
            "candidates_json": ["od_600", "glucose"],
            "is_confirmed": False,
            **fields,
        }
        mapping = MetricMapping(id=uuid4(), data_source_id=source.id, **values)
        db.add(mapping)
        db.commit()
        return mapping.id


def run_data_admission(client, api_key, run_id):
    """Return the run's admitted values by variable and its eligibility exclusions."""
    response = client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v1",
        headers={"X-Api-Key": api_key},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    values = {row["variable_name"]: row["values"] for row in data["variables"]}
    exclusions = [
        (row["variable_name"], row["ineligibility_reason"], row["count"])
        for row in data["eligibility_exclusions"]
    ]
    return values, exclusions


def glucose_plan(db) -> PilotCataloguePlan:
    """Return a plan over the current catalogue that approves glucose reported in mg/L."""
    catalogue = load_bounded_catalogue(db)
    metrics, units, *_ = catalogue
    metric = next(row for row in metrics if row.code == "glucose")
    source = next(row for row in units if row.symbol == "mg/L")
    return PilotCataloguePlan.model_validate_json(
        json.dumps(
            {
                "schema_version": 2,
                "expected_catalogue_digest": catalogue_snapshot(*catalogue)["catalogue_digest"],
                "reviewer": "Synthetic test fixture",
                "reviewed_at": datetime.now(timezone.utc).isoformat(),
                "metrics": [
                    {
                        "metric_id": str(metric.id),
                        "canonical_unit_id": str(metric.default_unit_id),
                        "absent_unit": "withhold",
                        "source_unit_ids": [str(source.id)],
                        "rationale": "Synthetic conversion oracle",
                        "conversions": [],
                    }
                ],
            }
        )
    )
