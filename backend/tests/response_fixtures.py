"""Shared response authoring, catalogue and worker claim fixtures."""

from datetime import datetime, timedelta, timezone
from unittest import mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.clock import utc_now
from app.core.rate_limit import limiter
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import DEVELOPER_USER_ID, DEVELOPMENT_SANDBOX_ID
from app.models.domain import MeasurementType, Run, Unit, UnitAlias
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.catalogue_readiness import catalogue_snapshot
from app.services.pilot_catalogue_plans import register_pilot_plan
from app.workers import response_runtime
from app.workers.process_identity import HostIdentity
from app.workers.response_control import claim_next_attempt


HOST = HostIdentity(boot_id=uuid4(), pid_namespace_inode=4026531836, service_instance_id=uuid4())


def clock_after(seconds: float):
    """Return a wall clock running ``seconds`` ahead, so a watchdog sees leases and deadlines lapse."""
    return lambda: utc_now() + timedelta(seconds=seconds)


@pytest.fixture
def responses(guarded_database, monkeypatch, api_client, principal_factory):
    limiter.reset()
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("AUTH_MODE", "disabled")
    monkeypatch.setenv("FEATURE_PLANNING_ENABLED", "true")
    monkeypatch.setenv("FEATURE_RESPONSES_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    with Session(engine) as db:
        seed_development(db)
        unit = Unit(id=uuid4(), symbol="g/L-synthetic", name="synthetic grams per litre", unit_type="test")
        db.add(unit)
        db.flush()
        metric = MeasurementType(
            id=uuid4(), code="synthetic_titer", name="Synthetic titer", data_type="numeric",
            default_unit_id=unit.id, is_active=True, is_reviewed=True, current_version=1,
        )
        db.add(metric)
        db.commit()
        catalogue = dict(unit_id=unit.id, metric_id=metric.id)
    actor = principal_factory(
        "scientist",
        id=DEVELOPER_USER_ID,
        display_name="Developer",
        principal_type="user",
        roles=["scientist"],
        workspace_id=DEVELOPMENT_SANDBOX_ID,
        workspace_slug="development-sandbox",
        workspace_name="Sandbox",
    )
    try:
        yield api_client(principal=actor), engine, actor, catalogue
    finally:
        engine.dispose()
        limiter.reset()


def _plan(db, catalogue, **overrides) -> PilotCataloguePlan:
    metrics = db.scalars(select(MeasurementType).order_by(MeasurementType.id)).all()
    units = db.scalars(select(Unit).order_by(Unit.id)).all()
    aliases = db.scalars(select(UnitAlias).order_by(UnitAlias.id)).all()
    approval = {
        "metric_id": catalogue["metric_id"], "canonical_unit_id": catalogue["unit_id"],
        "absent_unit": "withhold", "source_unit_ids": [], "rationale": "Explicit synthetic fixture",
        **overrides,
    }
    return PilotCataloguePlan(
        schema_version=2,
        expected_catalogue_digest=catalogue_snapshot(metrics, units, aliases)["catalogue_digest"],
        reviewer="Synthetic fixture reviewer (not a pilot approval)",
        reviewed_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
        metrics=[approval],
    )


def _activate_plan(engine, catalogue, **overrides) -> UUID:
    with Session(engine) as db:
        registration, report = register_pilot_plan(
            db, plan=_plan(db, catalogue, **overrides), operator="test-operator", activate=True
        )
        assert report["ready"], report["issues"]
        db.commit()
        return registration.id


def _spec(catalogue, method="max:v1"):
    return {
        "input": {"metric_id": str(catalogue["metric_id"]), "source_kind": "measurements"},
        "calculation": {"method": method},
        "output": {"unit_id": str(catalogue["unit_id"])},
    }


def _experiment_with_runs(client, engine, *, runs=2):
    created = client.post(
        "/api/experiments", headers={"Idempotency-Key": str(uuid4())},
        json={"name": "Titer study", "experiment_type": "optimization"},
    )
    assert created.status_code == 201, created.text
    experiment_id = UUID(created.json()["result"]["id"])
    with Session(engine) as db:
        rows = [
            Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, experiment_id=experiment_id,
                name=f"Home {index}", status="completed")
            for index in range(runs)
        ]
        foreign = Run(id=uuid4(), workspace_id=DEVELOPMENT_SANDBOX_ID, name="Unhomed", status="completed")
        db.add_all([*rows, foreign])
        db.commit()
        return experiment_id, [row.id for row in rows], foreign.id


def _etag(client, experiment_id):
    return client.get(f"/api/experiments/{experiment_id}").headers["ETag"]


def _put_responses(client, experiment_id, body, *, key=None, etag=None):
    return client.put(
        f"/api/experiments/{experiment_id}/responses", json=body,
        headers={"Idempotency-Key": key or str(uuid4()), "If-Match": etag or _etag(client, experiment_id)},
    )


def _recompute(client, experiment_id, body, *, key=None, etag=None, headers=None):
    request_headers = {"Idempotency-Key": key or str(uuid4())}
    if etag is not False:
        request_headers["If-Match"] = etag or _etag(client, experiment_id)
    return client.post(
        f"/api/experiments/{experiment_id}/responses/recompute", json=body,
        headers={**request_headers, **(headers or {})},
    )


def _versions(client, experiment_id):
    listed = client.get(f"/api/experiments/{experiment_id}/responses")
    assert listed.status_code == 200, listed.text
    return {row["label"]: row for row in listed.json()["responses"]}


def _titer_selection(client, engine, catalogue, *, runs=2):
    experiment_id, run_ids, unhomed = _experiment_with_runs(client, engine, runs=runs)
    created = _put_responses(client, experiment_id, {"responses": [
        {"label": "Titer", "position": 1, "is_primary": True, "spec": _spec(catalogue)},
    ]})
    assert created.status_code == 200, created.text
    version_id = _versions(client, experiment_id)["Titer"]["active_spec"]["id"]
    selection = {"run_ids": [str(run) for run in run_ids], "spec_version_ids": [version_id]}
    return experiment_id, selection, unhomed


def _queued_jobs(client, engine, catalogue, *, runs):
    _activate_plan(engine, catalogue)
    experiment_id, selection, _ = _titer_selection(client, engine, catalogue, runs=runs)
    admitted = _recompute(client, experiment_id, selection)
    assert admitted.status_code == 202, admitted.text
    return experiment_id


def _claim(db, **overrides):
    return claim_next_attempt(db, host=HOST, supervisor_pid=4242, supervisor_start_ticks=1, **overrides)


def claim_under(engine, host: HostIdentity):
    """Claim the next queued attempt under ``host``'s boot and PID namespace."""
    with Session(engine) as db:
        return claim_next_attempt(db, host=host, supervisor_pid=4242, supervisor_start_ticks=1)


class FakeProc:
    """Namespace links and mount tables keyed by PID; an exception value is raised on read."""

    def __init__(self, processes: dict[int, tuple[object, object]]) -> None:
        self._processes = processes

    def pids(self) -> list[int]:
        return sorted(self._processes)

    def _read(self, value: object) -> str:
        if isinstance(value, BaseException):
            raise value
        return value

    def pid_namespace(self, pid: int) -> str:
        return self._read(self._processes[pid][0])

    def mountinfo(self, pid: int) -> str:
        return self._read(self._processes[pid][1])


class FakeJournal:
    """A boot list, as journalctl output text or as the error reading it raises."""

    def __init__(self, listing: object) -> None:
        self._listing = listing

    def list_boots(self) -> str:
        if isinstance(self._listing, BaseException):
            raise self._listing
        return self._listing


def plain_boot_list(*boots: UUID) -> str:
    """Render ``journalctl --list-boots`` plain output, oldest first and the last current."""
    lines = ["IDX BOOT ID                          FIRST ENTRY                 LAST ENTRY"]
    for index, boot in enumerate(boots, start=1 - len(boots)):
        lines.append(
            f"{index:>3} {boot.hex} Mon 2026-11-02 08:11:02 UTC Wed 2026-11-04 19:40:13 UTC"
        )
    return "\n".join(lines) + "\n"


def runtime_supervisor_settings(monkeypatch, tmp_path, builder: str) -> dict:
    """Return the keyword arguments a response runtime builder gives its supervisor."""
    for setting in ("ATTEMPT_LEASE", "HEARTBEAT", "SQL_DEADLINE", "WALL_DEADLINE"):
        monkeypatch.delenv(f"RESPONSE_{setting}_SECONDS", raising=False)
    monkeypatch.setenv("UPLOAD_STORAGE_DIR", str(tmp_path))
    supervisor = mock.MagicMock()
    doubles = {"_host": mock.MagicMock(), "control_engine": mock.MagicMock()}
    for name, double in {**doubles, "ResponseSupervisor": supervisor}.items():
        monkeypatch.setattr(response_runtime, name, double)
    getattr(response_runtime, builder)()
    return supervisor.call_args.kwargs
