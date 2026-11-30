"""Restamp of channel unit evidence recorded under a superseded fingerprint."""

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import MeasurementChannel, MeasurementType, MetricMapping, Run, Unit
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.audit_context import AuditContext
from app.services.scientific_catalog import unit_evidence_fingerprints
from tests.unit_resolution_support import (
    create_run,
    glucose_plan,
    ingest,
    prepare_ingest_env,
    run_data_admission,
)

API_KEY = "test-unit-resolution-key"

pytestmark = pytest.mark.integration


def _channel(db, run_id) -> MeasurementChannel:
    return db.scalars(select(MeasurementChannel).where(MeasurementChannel.run_id == run_id)).one()


SUPERSEDED_GLOBAL_DIGEST = "77ee26e3" + "0" * 56


@pytest.fixture
def superseded(requires_postgres, monkeypatch, tmp_path, client):
    api_key = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    with SessionLocal() as db:
        db.query(MeasurementType).filter_by(code="glucose").one().is_reviewed = True
        db.commit()
    run_id = UUID(create_run("superseded-evidence"))
    ingest(
        client, api_key, "superseded.csv", "Time (h),Glucose (mg/L)\n0,1000\n1,2000\n", str(run_id)
    )
    with SessionLocal() as db:
        channel = _channel(db, run_id)
        channel.unit_evidence = {
            **channel.unit_evidence,
            "catalogue_fingerprint": SUPERSEDED_GLOBAL_DIGEST,
        }
        db.commit()
        return run_id, db.get(Run, run_id).workspace_id


def _fingerprint(db, run_id):
    return _channel(db, run_id).unit_evidence["catalogue_fingerprint"]


def _restamp(workspace_id, plan, *, apply):
    from app.db.database import engine
    from app.db.scientific_readiness import restamp_workspace

    return restamp_workspace(
        engine,
        workspace_id,
        plan,
        ctx=AuditContext(actor_name="Restamp test", source="test") if apply else None,
        reason="Superseded global digest" if apply else None,
    )


def test_superseded_evidence_that_still_holds_is_restamped_after_a_dry_run(superseded, client):
    from app.services.scientific_catalog import workspace_has_stale_catalogue

    run_id, workspace_id = superseded
    with SessionLocal() as db:
        plan = glucose_plan(db)
        before = db.get(Run, run_id).data_revision
    dry = _restamp(workspace_id, plan, apply=False)
    assert (dry["examined"], dry["restamped"], dry["still_stale"]) == (2, 2, {})
    with SessionLocal() as db:
        assert db.get(Run, run_id).data_revision == before
        assert workspace_has_stale_catalogue(db, workspace_id) is True
    applied = _restamp(workspace_id, plan, apply=True)
    assert (applied["examined"], applied["restamped"], applied["still_stale"]) == (2, 2, {})
    with SessionLocal() as db:
        assert db.get(Run, run_id).data_revision == before + 1
        assert workspace_has_stale_catalogue(db, workspace_id) is False
        channel = _channel(db, run_id)
        assert (
            _fingerprint(db, run_id)
            == unit_evidence_fingerprints(db)[str(channel.measurement_type_id)]
        )
        assert channel.value == [1.0, 2.0]
    assert run_data_admission(client, API_KEY, str(run_id)) == ({"glucose": [1.0, 2.0]}, [])
    assert _restamp(workspace_id, plan, apply=True)["examined"] == 0


def test_catalogue_status_reports_only_the_selected_workspace(superseded, client):
    from app.models.domain import Role, Workspace, WorkspaceMembership

    _, workspace_id = superseded
    other_id = uuid4()
    with SessionLocal() as db:
        member = db.scalars(
            select(WorkspaceMembership.service_principal_id).where(
                WorkspaceMembership.workspace_id == workspace_id,
                WorkspaceMembership.service_principal_id.is_not(None),
            )
        ).one()
        db.add(Workspace(id=other_id, slug="catalogue-status-other", name="Other lab"))
        db.flush()
        db.add(
            WorkspaceMembership(
                id=uuid4(),
                workspace_id=other_id,
                service_principal_id=member,
                role_id=db.scalar(select(Role.id).where(Role.name == "viewer")),
            )
        )
        db.commit()
    key = {"X-Api-Key": API_KEY}

    def status(selected):
        return client.get("/api/catalogue-status", headers={**key, "X-Workspace-ID": str(selected)})

    assert status(workspace_id).json() == {"stale": True}
    assert status(other_id).json() == {"stale": False}
    with SessionLocal() as db:
        plan = glucose_plan(db)
    _restamp(workspace_id, plan, apply=True)
    assert status(workspace_id).json() == {"stale": False}
    hidden = status(uuid4())
    assert (hidden.status_code, hidden.json()["detail"]) == (404, {"code": "workspace_not_found"})


def test_superseded_evidence_stays_stale_when_its_unit_chain_changed(superseded):
    from app.services.scientific_catalog import workspace_has_stale_catalogue

    run_id, workspace_id = superseded
    with SessionLocal() as db:
        milligrams = db.query(Unit).filter_by(symbol="mg/L").one()
        milligrams.conversion_factor_numerator, milligrams.conversion_factor_denominator = 1, 100
        db.commit()
        plan = glucose_plan(db)
        before = db.get(Run, run_id).data_revision
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["examined"], report["restamped"]) == (2, 0)
    assert report["still_stale"] == {"unit_evidence_changed": 2}
    with SessionLocal() as db:
        assert db.get(Run, run_id).data_revision == before
        assert workspace_has_stale_catalogue(db, workspace_id) is True
        assert _fingerprint(db, run_id) == SUPERSEDED_GLOBAL_DIGEST


def test_a_channel_with_a_point_that_no_longer_converts_stays_stale(superseded):
    run_id, workspace_id = superseded
    with SessionLocal() as db:
        _channel(db, run_id).source_value = [1000.0, 3000.0]
        db.commit()
        plan = glucose_plan(db)
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["restamped"], report["still_stale"]) == (0, {"unit_evidence_changed": 2})
    with SessionLocal() as db:
        assert _fingerprint(db, run_id) == SUPERSEDED_GLOBAL_DIGEST


def test_stale_total_leaves_out_archived_workspaces(superseded):
    from app.models.domain import Workspace
    from app.services.scientific_catalog import stale_observation_count

    _, workspace_id = superseded
    with SessionLocal() as db:
        assert stale_observation_count(db) == 2
        db.get(Workspace, workspace_id).status = "archived"
        db.commit()
        assert stale_observation_count(db) == 0


def test_unitless_rows_are_restamped_when_their_canonical_target_changes(superseded, client):
    from app.db.adopt_canonical_units import CanonicalUnitPlan, adopt_canonical_units
    from app.services.scientific_catalog import workspace_has_stale_catalogue

    _, workspace_id = superseded
    run_id = UUID(create_run("unitless-target-change"))
    ingest(
        client, API_KEY, "unitless.csv", "Time (h),OD 600,pH\n0,0.4,7.0\n1,0.8,6.9\n", str(run_id)
    )
    with SessionLocal() as db:
        for code in ("od_600", "ph"):
            db.query(MeasurementType).filter_by(code=code).one().is_reviewed = True
        db.commit()
        canonical = {"od_600": "AU", "ph": "pH"}
        adopt_canonical_units(
            db,
            CanonicalUnitPlan(workspace_scope="all", units=canonical),
            actor="Restamp test",
            apply=True,
        )
        db.commit()
        payload = glucose_plan(db).model_dump(mode="json")
        for code, symbol in canonical.items():
            unit = db.query(Unit).filter_by(symbol=symbol).one()
            payload["metrics"].append(
                {
                    "metric_id": str(db.query(MeasurementType).filter_by(code=code).one().id),
                    "canonical_unit_id": str(unit.id),
                    "absent_unit": "withhold",
                    "source_unit_ids": [str(unit.id)],
                    "rationale": f"Synthetic unit {symbol}",
                    "conversions": [],
                }
            )
        plan = PilotCataloguePlan.model_validate_json(json.dumps(payload))
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["restamped"], report["still_stale"]) == (6, {})
    with SessionLocal() as db:
        assert workspace_has_stale_catalogue(db, workspace_id) is False
    assert sorted(run_data_admission(client, API_KEY, str(run_id))[1]) == [
        ("od_600", "reported_unit_missing", 2),
        ("ph", "reported_unit_missing", 2),
    ]


def _stays_stale(run_id, workspace_id) -> None:
    with SessionLocal() as db:
        plan = glucose_plan(db)
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["restamped"], report["still_stale"]) == (0, {"unit_evidence_changed": 2})
    with SessionLocal() as db:
        assert _fingerprint(db, run_id) == SUPERSEDED_GLOBAL_DIGEST


@pytest.mark.parametrize("reported", [[0.0, 0.0], [0.0, 2000.0]])
def test_a_value_that_converts_under_any_factor_proves_no_conversion(superseded, reported):
    run_id, workspace_id = superseded
    with SessionLocal() as db:
        channel = _channel(db, run_id)
        channel.source_value = reported
        channel.value = [value / 1000 for value in reported]
        milligrams = db.query(Unit).filter_by(symbol="mg/L").one()
        milligrams.conversion_factor_numerator, milligrams.conversion_factor_denominator = 1, 100
        db.commit()
    _stays_stale(run_id, workspace_id)


def test_a_converted_channel_without_reported_values_stays_stale(superseded):
    run_id, workspace_id = superseded
    with SessionLocal() as db:
        _channel(db, run_id).source_value = None
        db.commit()
    _stays_stale(run_id, workspace_id)


def test_a_mapping_unit_that_no_longer_names_the_source_unit_stays_stale(superseded):
    run_id, workspace_id = superseded
    with SessionLocal() as db:
        db.query(MetricMapping).one().unit_symbol_raw = "g/L"
        db.commit()
    _stays_stale(run_id, workspace_id)


@pytest.fixture
def chunked(requires_postgres, monkeypatch, tmp_path, client):
    """Three stale glucose channels of one run, each stored as chunks of 2, 2 and 1 points."""
    api_key = prepare_ingest_env(monkeypatch, tmp_path / "uploads")
    monkeypatch.setattr("app.services.measurement_channels.CHUNK_POINTS", 2)
    with SessionLocal() as db:
        db.query(MeasurementType).filter_by(code="glucose").one().is_reviewed = True
        db.commit()
    run_id = UUID(create_run("chunked-evidence"))
    for offset, name in enumerate(("first.csv", "second.csv", "third.csv")):
        rows = "".join(f"{row},{1000 * (row + 1 + offset)}\n" for row in range(5))
        ingest(client, api_key, name, f"Time (h),Glucose (mg/L)\n{rows}", str(run_id))
    with SessionLocal() as db:
        channels = _chunks(db, run_id)
        assert [row.point_count for row in channels] == [2, 2, 1] * 3
        for row in channels:
            row.unit_evidence = {
                **row.unit_evidence,
                "catalogue_fingerprint": SUPERSEDED_GLOBAL_DIGEST,
            }
        db.commit()
        return run_id, db.get(Run, run_id).workspace_id, glucose_plan(db)


def _chunks(db, run_id) -> list[MeasurementChannel]:
    return db.scalars(
        select(MeasurementChannel)
        .where(MeasurementChannel.run_id == run_id)
        .order_by(
            MeasurementChannel.ingestion_job_id,
            MeasurementChannel.acquisition_source_segment_id,
            MeasurementChannel.chunk_no,
        )
    ).all()


def _stale_points(db, run_id) -> list[int]:
    return [
        row.point_count
        for row in _chunks(db, run_id)
        if row.unit_evidence["catalogue_fingerprint"] == SUPERSEDED_GLOBAL_DIGEST
    ]


@pytest.mark.parametrize(
    ("cap", "limit", "pages"),
    [
        ("RESTAMP_ROWS", 4, 3),
        ("RESTAMP_ROWS", 6, 2),
        ("RESTAMP_POINTS", 10, 2),
        ("RESTAMP_POINTS", 1, 3),
    ],
)
def test_restamp_pages_take_whole_channels_within_the_caps(chunked, monkeypatch, cap, limit, pages):
    run_id, workspace_id, plan = chunked
    monkeypatch.setattr(f"app.services.unit_evidence_restamp.{cap}", limit)
    with SessionLocal() as db:
        before = db.get(Run, run_id).data_revision
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["pages"], report["examined"], report["restamped"]) == (pages, 15, 15)
    with SessionLocal() as db:
        assert _stale_points(db, run_id) == []
        assert db.get(Run, run_id).data_revision == before + pages


def test_one_failing_chunk_keeps_its_whole_channel_stale(chunked):
    run_id, workspace_id, plan = chunked
    with SessionLocal() as db:
        _chunks(db, run_id)[4].source_value = [3000.0, 9000.0]
        db.commit()
    report = _restamp(workspace_id, plan, apply=True)
    assert (report["examined"], report["restamped"]) == (15, 10)
    assert report["still_stale"] == {"unit_evidence_changed": 5}
    with SessionLocal() as db:
        assert _stale_points(db, run_id) == [2, 2, 1]
        assert {
            row.acquisition_source_segment_id
            for row in _chunks(db, run_id)
            if row.unit_evidence["catalogue_fingerprint"] == SUPERSEDED_GLOBAL_DIGEST
        } == {_chunks(db, run_id)[4].acquisition_source_segment_id}
