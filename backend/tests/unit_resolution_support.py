"""Shared setup for the unit-resolution ingestion tests (#634, #637)."""

import io
import json
import math
from datetime import datetime, timezone
from fractions import Fraction
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.core.tokens import TokenType, decode_token
from app.db.database import SessionLocal, engine
from app.db.seeds.runner import seed_metrics
from app.models.domain import (
    CommandReceipt,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Run,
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
from tests.factories.users import (
    commit_membership,
    commit_user,
    session_authorization,
)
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


def ingest_session(role: str = "admin", *, name: str = "Ingest Tester") -> str:
    """Commit a workspace member and return its Authorization value."""
    with SessionLocal() as db:
        if db.get(Workspace, INGEST_WORKSPACE_ID) is None:
            db.add(
                Workspace(id=INGEST_WORKSPACE_ID, slug=INGEST_WORKSPACE_SLUG, name="Ingest Tests")
            )
            db.commit()
    user_id = commit_user(f"ingest-{uuid4().hex}@example.test", display_name=name)
    commit_membership(user_id, INGEST_WORKSPACE_ID, role)
    return session_authorization(user_id)


@pytest.fixture
def ingest_auth(requires_postgres):
    return ingest_session()


def session_user(auth: str) -> UUID:
    """Read the account id from a test session's Authorization value."""
    return decode_token(auth.removeprefix("Bearer "), TokenType.ACCESS).subject


def keyed(headers: dict[str, str], key: str | None = None) -> dict[str, str]:
    """Return ``headers`` with ``key``, or a fresh key, as the command's ``Idempotency-Key``."""
    return {**headers, "Idempotency-Key": key or str(uuid4())}


def ingest_principal(role: str) -> Principal:
    """Commit a session and workspace membership for a direct command test."""
    auth = ingest_session(role)
    claims = decode_token(auth.removeprefix("Bearer "), TokenType.ACCESS)
    workspace = WorkspaceAccess(
        id=INGEST_WORKSPACE_ID, slug=INGEST_WORKSPACE_SLUG, name="Ingest Tests", role=role
    )
    return Principal(
        id=claims.subject,
        display_name="Ingest Tester",
        principal_type="user",
        roles=[],
        workspaces=[workspace],
        active_workspace=workspace,
        credential_type="session",
        session_id=claims.session_id,
        credential_expires_at=claims.expires_at,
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


def remove_ingest_membership(auth: str) -> None:
    """Deactivate the workspace membership of the account named by the test session."""
    with SessionLocal() as db:
        membership = db.scalars(
            select(WorkspaceMembership).where(
                WorkspaceMembership.workspace_id == INGEST_WORKSPACE_ID,
                WorkspaceMembership.user_id == session_user(auth),
            )
        ).one()
        membership.is_active = False
        db.commit()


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


def manual_sample(client, headers, run_id, **fields) -> str:
    """Create a manual sample and return its recorded ID."""
    response = client.post(
        f"/api/runs/{run_id}/samples",
        json={"sample_code": "S-manual", **(fields or {"sample_time_hours": 12})},
        headers=keyed(headers),
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def manual_result(client, headers, sample_id, **value) -> str:
    """Create a manual assay result and return its recorded ID."""
    response = client.post(
        f"/api/samples/{sample_id}/assay-results", json=value, headers=keyed(headers)
    )
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def upload(client, auth, filename, csv_content, run_id, *, file_kind=None):
    data = {"timezone": "UTC", "run_id": run_id}
    if file_kind is not None:
        data["file_kind"] = file_kind
    files = {"file": (filename, io.BytesIO(csv_content.encode("utf-8")), "text/csv")}
    return client.post(
        "/api/upload",
        data=data,
        files=files,
        headers=keyed({"Authorization": auth}),
    )


def ingest(client, auth, filename, csv_content, run_id, *, file_kind=None) -> dict:
    """Upload one file, run the worker once, and return the public job detail."""
    response = upload(client, auth, filename, csv_content, run_id, file_kind=file_kind)
    assert response.status_code == 202, response.text
    payload = response.json()
    assert ingestion_job_loop(engine).run_once()
    detail = client.get(
        f"/api/ingestions/{payload['job_id']}",
        headers={"Authorization": auth},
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


def choose_mapping_and_reprocess(client, auth, run_id, column, data_source_id, body) -> None:
    """Confirm a mapping edit and reprocess the source through the worker."""
    headers = keyed({"Authorization": auth})
    response = client.patch(
        f"/api/metric-mappings/{mapping_for(run_id, column).id}",
        json={**body, "confirm": True},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    reprocess_ingestion(client, auth, data_source_id)


def reprocess_ingestion(client, auth, data_source_id) -> None:
    """Queue a public reprocess and require the worker to complete it."""
    response = client.post(
        f"/api/ingestions/{data_source_id}/reprocess",
        json={"change_reason": "recalibration"},
        headers=keyed({"Authorization": auth}),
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


def unit_evidence(channel: MeasurementChannel) -> dict:
    """Return the scientific unit evidence a channel row records."""
    assert channel.unit_evidence is not None
    return channel.unit_evidence


def channel_rows(run_id: str, column_name: str) -> list[MeasurementChannel]:
    with SessionLocal() as db:
        return (
            db.query(MeasurementChannel)
            .filter(
                MeasurementChannel.run_id == UUID(str(run_id)),
                MeasurementChannel.column_name == column_name,
            )
            .order_by(MeasurementChannel.chunk_no)
            .all()
        )


def curated_codes(run_id: str) -> set[str]:
    with SessionLocal() as db:
        rows = (
            db.query(MeasurementType.code)
            .join(MeasurementChannel, MeasurementChannel.measurement_type_id == MeasurementType.id)
            .filter(MeasurementChannel.run_id == UUID(str(run_id)))
            .distinct()
            .all()
        )
        return {code for (code,) in rows}


def stored_unit_values(run_id: str, code: str) -> tuple[set[str], list[float]]:
    """Return the stored units and values for a curated metric, in time order."""
    with SessionLocal() as db:
        rows = db.execute(
            select(Unit.symbol, MeasurementChannel.time_hours, MeasurementChannel.value)
            .join(MeasurementType, MeasurementType.id == MeasurementChannel.measurement_type_id)
            .join(Unit, Unit.id == MeasurementChannel.unit_id)
            .where(MeasurementChannel.run_id == UUID(str(run_id)), MeasurementType.code == code)
        ).all()
    symbols: set[str] = set()
    points: list[tuple[float, float]] = []
    for symbol, times, values in rows:
        symbols.add(symbol)
        for time_hours, number in zip(times, values, strict=True):
            assert not math.isnan(number)
            points.append((time_hours, number))
    points.sort(key=lambda item: item[0])
    return symbols, [number for _, number in points]


def prepare_ingest_env(monkeypatch, tmp_path) -> str:
    """Isolate uploads, seed the catalog, and return a workspace session."""
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    tmp_path.mkdir(exist_ok=True)
    prepare_catalog()
    return ingest_session()


@pytest.fixture
def gas_flow_ingest_env(requires_postgres, monkeypatch, tmp_path):
    auth = prepare_ingest_env(monkeypatch, tmp_path)
    adopt_default_units(GAS_UNITS)
    return auth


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
            workspace_id=db.get_one(Run, run_id).workspace_id,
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


def run_data_admission(client, auth, run_id):
    """Return the run's admitted values by variable and its eligibility exclusions."""
    response = client.get(
        f"/api/runs/{run_id}/data?series_representation=acquisition-v2",
        headers={"Authorization": auth},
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


def _run_gas_channels(run):
    with SessionLocal() as db:
        rows = db.execute(
            select(MeasurementType.code, MeasurementChannel.acquisition_id, MeasurementType.id)
            .join(MeasurementType, MeasurementChannel.measurement_type_id == MeasurementType.id)
            .where(MeasurementChannel.run_id == UUID(run))
            .distinct()
        )
        return {
            code: {
                "metric_id": str(metric_id),
                "source_kind": "measurements",
                "assay_method": None,
                "acquisition_selection": {
                    "policy": "explicit_per_run:v1",
                    "bindings": [{"run_id": run, "acquisition_id": str(acquisition_id)}],
                },
            }
            for code, acquisition_id, metric_id in rows
        }


def ingest_run_gas(client, key, run, flow_header, rows, extra_header=""):
    adopt_default_units(
        {
            "o2_percent": "%",
            "co2_percent": "%",
            "inlet_o2_percent": "%",
            "vessel_volume": "L",
            "h2o_percent": "%",
            "o2_flow": "mol/h",
            "off_gas_flow": "mol/h",
        }
    )
    job = ingest(
        client,
        key,
        "off-gas.csv",
        f"Time (h),{flow_header},O2 (%),CO2 (%),Inlet O2 (%),Vessel Volume (L),rq (mol/mol){extra_header}\n"
        + rows,
        run,
    )
    assert job["status"] == "completed", job
    return _run_gas_channels(run)


def dry_gas_source(channels):
    return {
        "form": "composition",
        "lines": {
            "air": {
                "flow": channels["airflow_lpm"],
                "flow_basis": "dry",
                "fraction_basis": "dry",
                "oxygen": {"constant": 0.2095},
                "carbon_dioxide": {"constant": 0.0004},
                "inert": None,
                "water": None,
            },
        },
        "outlet": {
            "fraction_basis": "dry",
            "oxygen": channels["o2_percent"],
            "carbon_dioxide": channels["co2_percent"],
            "flow": None,
            "inert": None,
            "water": None,
        },
    }
