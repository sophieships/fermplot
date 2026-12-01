"""Shared plain-upload setup, requests, durable-state readers and ingested channel lineage.

It also holds the staging, preview and promotion requests the staged-file preview tests share,
and the signed-in technician and source profile requests the source profile suites share.
"""

import json
import math
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.endpoints import upload
from app.core.digests import sha256_hex
from app.core.layout_profile.grammar import LayoutProfile, canonical_json
from app.db.database import SessionLocal, engine
from app.db.seeds.workspaces import DEVELOPMENT_SANDBOX_ID
from app.models.domain import (
    CHANNEL_QUALITY_CODES,
    CHANNEL_VALUE_CONDITION_CODES,
    AuditLog,
    CommandReceipt,
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementChannel,
    MeasurementNormalized,
    MeasurementType,
    RetainedStorageCapacity,
    Role,
    Run,
    ScientificStorageReservation,
    ServicePrincipal,
    ServicePrincipalRole,
    TargetType,
    Unit,
    UploadedFile,
    User,
    Workspace,
    WorkspaceMembership,
)
from app.services.acquisitions import ensure_source_segment
from app.services.scientific_eligibility import EVIDENCE_KEY
from app.workers.ingestion import IngestionWorker
from tests.layout_profile_fixtures import HOURS, document, value
from tests.password_fixtures import suite_password_hash
from tests.unit_resolution_support import (
    INGEST_WORKSPACE_ID,
    adopt_default_units,
    keyed,
    prepare_ingest_env,
)

PLAIN_CSV = b"Time (h),OD 600\n0,0.1\n1,0.2\n"
NAIVE_CSV = b"Timestamp,OD 600\n2025-01-15T08:00:00,0.10\n2025-01-15T09:00:00,0.25\n"
QUEUE_MODELS = (UploadedFile, Run, DataSource, IngestionJob)


@pytest.fixture
def uploads(planning, monkeypatch, tmp_path):
    """Yield the planning client and engine with uploads stored under ``tmp_path``."""
    client, engine, actor = planning
    monkeypatch.setattr(upload, "UPLOAD_STORAGE_DIR", tmp_path)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    return client, engine, actor


def _plain_upload(client, *, content=PLAIN_CSV, filename="plain.csv", headers=None, **data):
    return client.post(
        "/api/upload",
        headers=keyed({}) if headers is None else headers,
        data={"timezone": "UTC", **data},
        files={"file": (filename, content, "text/csv")},
    )


def _upload_capacity(engine, tmp_path, *, minimum_free_bytes=0):
    with Session(engine) as db:
        db.add(
            RetainedStorageCapacity(
                id=1,
                volume_device=tmp_path.stat().st_dev,
                minimum_free_bytes=minimum_free_bytes,
                measurement_digest="a" * 64,
            )
        )
        db.commit()


def _new_run(engine, *, workspace_id=DEVELOPMENT_SANDBOX_ID, timezone="UTC"):
    with Session(engine) as db:
        run = Run(
            workspace_id=workspace_id, name="Attach target", status="completed", timezone=timezone
        )
        db.add(run)
        db.commit()
        return str(run.id)


def _row_counts(engine, models=QUEUE_MODELS):
    with Session(engine) as db:
        return {model.__name__: db.query(model).count() for model in models}


def _upload_audits(engine):
    with Session(engine) as db:
        return sorted(
            (row.action, row.target_type, row.target_id)
            for row in db.query(AuditLog).filter(
                AuditLog.target_type.in_((TargetType.RUN, TargetType.UPLOAD))
            )
        )


def _reservation_states(engine):
    with Session(engine) as db:
        return [
            row.state
            for row in db.query(ScientificStorageReservation).order_by(
                ScientificStorageReservation.created_at
            )
        ]


def _job(engine, job_id):
    with Session(engine) as db:
        return db.get(IngestionJob, UUID(job_id))


def _stored_files(tmp_path):
    return sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*"))


def _receipts(engine, operation="uploads.create"):
    with Session(engine) as db:
        return sorted(
            (row.status_code, row.result_kind, str(row.result_id))
            for row in db.query(CommandReceipt).filter_by(operation=operation)
        )


def _finish_job(engine, job_id):
    with Session(engine) as db:
        job = db.get(IngestionJob, UUID(str(job_id)))
        job.status = "running"
        db.flush()
        job.status = "completed"
        job.completed_at = datetime.now(timezone.utc)
        db.commit()


def backdate_ingestion_job(engine, job_id, column: str) -> None:
    """Put one deadline column of the job a second behind the database clock."""
    assert column in {"available_at", "lease_expires_at"}
    with Session(engine) as db:
        db.execute(
            text(
                f"UPDATE ingestion_jobs SET {column} = statement_timestamp()"
                " - interval '1 second' WHERE id = :id"
            ),
            {"id": job_id},
        )
        db.commit()


def ingested_channel_source(db: Session, workspace_id: UUID) -> SimpleNamespace:
    """Flush a run, a timeseries source, its completed job and one parser segment."""
    run = Run(id=uuid4(), workspace_id=workspace_id, name="Channel run")
    db.add(run)
    db.flush()
    source = DataSource(
        id=uuid4(),
        workspace_id=workspace_id,
        run_id=run.id,
        source_kind="timeseries",
        source_type="csv_upload",
    )
    db.add(source)
    db.flush()
    segment = ensure_source_segment(
        db,
        source,
        channel_key="OD 600",
        channel_kind="parser_column",
        coordinate_frame="source_relative",
    )
    job = IngestionJob(
        id=uuid4(),
        data_source_id=source.id,
        status="completed",
        completed_at=datetime.now(timezone.utc),
    )
    db.add(job)
    db.flush()
    return SimpleNamespace(run=run, source=source, segment=segment, job=job)


def measurement_channel(lineage: SimpleNamespace, metric_id: UUID, **changes) -> MeasurementChannel:
    """Return a valid three-point channel row of ``lineage`` with ``changes`` applied."""
    values = {
        "workspace_id": lineage.run.workspace_id,
        "run_id": lineage.run.id,
        "data_source_id": lineage.source.id,
        "ingestion_job_id": lineage.job.id,
        "acquisition_id": lineage.segment.acquisition_id,
        "acquisition_source_segment_id": lineage.segment.id,
        "column_name": "OD 600",
        "measurement_type_id": metric_id,
        "unit_resolution": "absent",
        "time_hours": [0.0, 1.0, 2.0],
        "value": [0.1, 0.2, 0.4],
        "row_index": [0, 1, 2],
        "point_count": 3,
        "first_time_hours": 0.0,
        "last_time_hours": 2.0,
        "min_value": 0.1,
        "max_value": 0.4,
        "last_value": 0.4,
    }
    return MeasurementChannel(**{**values, **changes})


def _comparable(value):
    return "NaN" if isinstance(value, float) and math.isnan(value) else value


def _summary(points: list[tuple]) -> tuple:
    finite = [
        (time, row, value) for row, time, value, condition, *_ in points if condition == "finite"
    ]
    return (
        len(points),
        min(point[1] for point in points),
        max(point[1] for point in points),
        min((value for *_, value in finite), default=None),
        max((value for *_, value in finite), default=None),
        max(finite)[2] if finite else None,
    )


def channel_parity(db: Session, job_id: UUID) -> tuple[dict, dict]:
    """Return one generation as its channel rows hold it and as its curated rows hold it.

    Each side maps ``(segment id, chunk number)`` to the chunk's constants, its points in
    row-index order and its summary columns. A curated row's chunk is the channel chunk
    that names its row index; a row no chunk names lands in chunk ``None``.
    """
    channels = db.scalars(
        select(MeasurementChannel)
        .where(MeasurementChannel.ingestion_job_id == job_id)
        .order_by(MeasurementChannel.acquisition_source_segment_id, MeasurementChannel.chunk_no)
    ).all()
    chunk_of = {
        (channel.acquisition_source_segment_id, row): channel.chunk_no
        for channel in channels
        for row in channel.row_index
    }
    stored = {}
    for channel in channels:
        n = channel.point_count
        points = [
            (
                channel.row_index[i],
                channel.time_hours[i],
                _comparable(channel.value[i]),
                CHANNEL_VALUE_CONDITION_CODES[(channel.value_condition or [0] * n)[i]],
                CHANNEL_QUALITY_CODES[(channel.quality or [0] * n)[i]],
                (channel.flag_detail or {}).get(str(channel.row_index[i])),
                (channel.ts_utc or [None] * n)[i],
            )
            for i in range(n)
        ]
        stored[(channel.acquisition_source_segment_id, channel.chunk_no)] = {
            "constants": (
                channel.measurement_type_id,
                channel.unit_id,
                channel.unit_resolution,
                channel.unit_evidence,
                channel.time_source,
                channel.timezone,
            ),
            "points": points,
            "summary": (
                channel.point_count,
                channel.first_time_hours,
                channel.last_time_hours,
                channel.min_value,
                channel.max_value,
                channel.last_value,
            ),
        }
    rows: dict = {}
    for point, normalized in db.execute(
        select(Measurement, MeasurementNormalized)
        .join(
            MeasurementNormalized, Measurement.normalized_measurement_id == MeasurementNormalized.id
        )
        .where(Measurement.ingestion_job_id == job_id)
    ).all():
        row = point.observation_origin["row_index"]
        key = (
            point.acquisition_source_segment_id,
            chunk_of.get((point.acquisition_source_segment_id, row)),
        )
        entry = rows.setdefault(
            key,
            {
                "constants": (
                    point.measurement_type_id,
                    point.unit_id,
                    normalized.unit_resolution,
                    (normalized.norm_metadata or {}).get(EVIDENCE_KEY),
                    point.time_source,
                    point.timezone,
                ),
                "points": [],
            },
        )
        entry["points"].append(
            (
                row,
                point.time_hours,
                _comparable(point.value_numeric),
                point.value_condition,
                point.quality,
                normalized.validation_flags,
                None if point.time_source == "projected" else point.ts_utc,
            )
        )
    for entry in rows.values():
        entry["points"].sort()
        entry["summary"] = _summary(entry["points"])
    return stored, rows


def _stage(
    client, headers, *, content=PLAIN_CSV, filename="staged.csv", media="text/csv", key=None
):
    return client.post(
        "/api/source-files", headers=keyed(headers, key), files={"file": (filename, content, media)}
    )


def _promote(client, headers, staged_id, run_id, *, key=None, **form):
    fields = {"run_id": run_id, "timezone": "UTC", "staged_file_id": staged_id, **form}
    return client.post(
        "/api/upload",
        files={name: (None, value) for name, value in fields.items()},
        headers=keyed(headers, key),
    )


def _ingest(*, refusal: str | None = None) -> None:
    with SessionLocal() as db:
        worker = IngestionWorker(db, heartbeat_session_factory=None)
        if refusal is None:
            assert worker.run_once() is not None
            return
        with pytest.raises(Exception, match=refusal):
            worker.run_once()


def _staged_reservation(engine, staged_id):
    with Session(engine) as db:
        reservation = db.scalar(
            select(ScientificStorageReservation).where(
                ScientificStorageReservation.request_id == UUID(str(staged_id))
            )
        )
        capacity = db.get(RetainedStorageCapacity, 1)
        return reservation.state, reservation.remaining_bytes, capacity.reserved_bytes


@pytest.fixture
def previewing(requires_postgres, monkeypatch, tmp_path):
    headers = {"X-Api-Key": prepare_ingest_env(monkeypatch, tmp_path)}
    adopt_default_units({"temperature": "C", "ph": "pH", "do": "%"})
    _upload_capacity(engine, tmp_path)
    return headers


def _staged(client, headers, filename, content) -> str:
    response = _stage(client, headers, content=content, filename=filename)
    assert response.status_code == 201, response.text
    return response.json()["result"]["id"]


def _preview(client, headers, staged_id, profile: LayoutProfile | dict, timezone, *, channels=None):
    document = profile if isinstance(profile, dict) else json.loads(canonical_json(profile))
    body = {"layout_profile": document, "timezone": timezone}
    if channels is not None:
        body["channels"] = channels
    return client.post(
        f"/api/source-files/{staged_id}/preview",
        json=body,
        headers=headers,
    )


def _previewed(client, headers, staged_id, profile, timezone) -> dict:
    response = _preview(client, headers, staged_id, profile, timezone)
    assert response.status_code == 200, response.text
    return response.json()


def _promoted(client, headers, staged_id, profile, timezone, run_id) -> str:
    response = _promote(
        client,
        headers,
        staged_id,
        run_id,
        layout_profile=canonical_json(profile),
        timezone=timezone,
    )
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


OTHER_KEY = "source-profile-other-workspace-key"


def other_workspace() -> UUID:
    """Seed a second workspace whose one technician is the service principal ``OTHER_KEY``."""
    other = Workspace(id=uuid4(), slug="profiles-other", name="Profiles Other")
    with Session(engine) as db:
        db.add(other)
        principal = ServicePrincipal(
            id=uuid4(), name="profiles-other", api_key_hash=sha256_hex(OTHER_KEY.encode())
        )
        db.add(principal)
        db.flush()
        db.add(
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=other.id,
                role_id=db.query(Role.id).filter(Role.name == "technician").scalar(),
                service_principal_id=principal.id,
            )
        )
        db.commit()
        return other.id


def metric_rule(code: str, symbol: str) -> dict[str, str]:
    """Return a channel rule binding a channel to the metric ``code`` in the unit ``symbol``."""
    with Session(engine) as db:
        metric = db.scalar(select(MeasurementType.id).where(MeasurementType.code == code))
        unit = db.scalar(select(Unit.id).where(Unit.symbol == symbol))
    return {"action": "metric", "metric_id": str(metric), "unit_id": str(unit)}


def catalogue_admin(headers: dict[str, str]) -> None:
    """Give the service principal behind ``headers`` the platform admin role."""
    with Session(engine) as db:
        service = db.scalars(
            select(ServicePrincipal).where(
                ServicePrincipal.api_key_hash == sha256_hex(headers["X-Api-Key"].encode())
            )
        ).one()
        admin = db.scalar(select(Role.id).where(Role.name == "admin"))
        db.add(ServicePrincipalRole(service_principal_id=service.id, role_id=admin))
        db.commit()


PROFILE_PASSWORD = "source-profile-suite-password"
PROFILE_TECHNICIAN = "profile-technician@fermplot.local"
PROFILE_VIEWER = "profile-viewer@fermplot.local"
PROFILE_LAYOUT = document(["Time (h)", "OD 600"], [HOURS, value()])


@pytest.fixture
def profiling(previewing, client, monkeypatch):
    """Seed a technician and a viewer in the ingest workspace beside its API key.

    ``session(email)`` signs that member in and returns its headers; ``api_key()`` returns
    the key's headers. Each switches the deployment's auth mode to its own.
    """
    with Session(engine) as db:
        for email, role in ((PROFILE_TECHNICIAN, "technician"), (PROFILE_VIEWER, "viewer")):
            user = User(
                id=uuid4(),
                email=email,
                display_name=email.split("@")[0],
                password_hash=suite_password_hash(PROFILE_PASSWORD),
                is_active=True,
            )
            db.add(user)
            db.flush()
            db.add(
                WorkspaceMembership(
                    id=uuid4(),
                    workspace_id=INGEST_WORKSPACE_ID,
                    user_id=user.id,
                    role_id=db.scalar(select(Role.id).where(Role.name == role)),
                    is_active=True,
                )
            )
        db.commit()
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("JWT_SECRET", "source-profile-suite-secret-of-enough-length")

    def session(email: str = PROFILE_TECHNICIAN) -> dict[str, str]:
        monkeypatch.setenv("AUTH_MODE", "jwt")
        client.cookies.clear()
        response = client.post(
            "/api/auth/login", json={"email": email, "password": PROFILE_PASSWORD}
        )
        assert response.status_code == 200, response.text
        return {"X-Workspace-ID": str(INGEST_WORKSPACE_ID)}

    def api_key() -> dict[str, str]:
        monkeypatch.setenv("AUTH_MODE", "api_key")
        return dict(previewing)

    return SimpleNamespace(session=session, api_key=api_key)


def _propose(client, headers, staged_id, layout=PROFILE_LAYOUT, *, profile_id=None, **fields):
    body = {"source_file_id": staged_id, "timezone": "UTC", "layout": layout}
    if profile_id is None:
        return client.post(
            "/api/source-profiles",
            json={"name": "Plate reader", **body, **fields},
            headers=keyed(headers),
        )
    return client.post(
        f"/api/source-profiles/{profile_id}/revisions",
        json={**body, **fields},
        headers=keyed(headers),
    )


def _profile(client, headers, profile_id) -> dict:
    response = client.get(f"/api/source-profiles/{profile_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _decide(client, headers, profile_id, revision_id, verdict="approve", **body):
    return client.post(
        f"/api/source-profiles/{profile_id}/revisions/{revision_id}/{verdict}",
        json=body if verdict == "approve" else None,
        headers=keyed(headers),
    )


def _approved_revision(
    client, headers, staged_id, layout=PROFILE_LAYOUT, *, profile_id=None, **fields
) -> tuple[str, str]:
    """Propose and approve a revision: a new profile's first, or the next of ``profile_id``."""
    proposing = headers
    if profile_id is not None:
        etag = client.get(f"/api/source-profiles/{profile_id}", headers=headers).headers["ETag"]
        proposing = {**headers, "If-Match": etag}
    created = _propose(client, proposing, staged_id, layout, profile_id=profile_id, **fields)
    assert created.status_code == 201, created.text
    profile_id = profile_id or created.json()["result"]["id"]
    revision = _profile(client, headers, profile_id)["revisions"][0]
    approved = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=revision["preview_digest"],
        source_file_id=staged_id,
    )
    assert approved.status_code == 200, approved.text
    return profile_id, revision["id"]
