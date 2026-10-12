"""PostgreSQL race coverage for revision-addressed run-data reads."""

from __future__ import annotations

from contextlib import contextmanager
from time import sleep
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.endpoints import runs as runs_endpoint
from app.services import series_queries
from app.core.authorization import active_workspace
from app.db import database as database_module
from app.db.database import ScientificReadUnavailable, scientific_read_session
from app.schemas.runs import RunComparisonRequest
from app.models.domain import Sample, RunEvent, ProcessPhase, Measurement, MeasurementType, Run, Unit, Workspace
from app.services.scientific_catalog import scientific_catalog_fingerprint
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.audit_context import AuditContext
from app.services.sample_writes import create_assay_result
from app.services.unit_resolution import UnitResolver
from tests.scientific_read_fixtures import establish_scientific_read_fixture
from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep


@pytest.mark.integration
def test_scientific_budget_settings_do_not_become_server_cursor_queries(guarded_database):
    engine = create_engine(guarded_database.database_url)
    try:
        with scientific_read_session(engine) as reader:
            result = reader.execute(
                text("SELECT generate_series(1, 5)"), execution_options={"yield_per": 2}
            )
            assert list(result.scalars()) == [1, 2, 3, 4, 5]
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("statement_ms,total_ms,delays", [(50, 500, [0.15]), (500, 250, [0.15, 0.15])])
def test_scientific_timeout_closes_snapshot_and_restores_reused_connection(
    guarded_database, monkeypatch, statement_ms, total_ms, delays
):
    monkeypatch.setattr(database_module, "SCIENTIFIC_STATEMENT_TIMEOUT_MS", statement_ms)
    monkeypatch.setattr(database_module, "SCIENTIFIC_READ_TIMEOUT_MS", total_ms)
    engine = create_engine(guarded_database.database_url, pool_size=1, max_overflow=0)
    observer_engine = create_engine(guarded_database.database_url)
    try:
        with engine.connect() as connection:
            pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
            defaults = connection.execute(text("SELECT current_setting('statement_timeout'), current_setting('lock_timeout')")).one()
        with pytest.raises(ScientificReadUnavailable):
            with scientific_read_session(engine) as reader:
                for delay in delays:
                    reader.execute(text("SELECT pg_sleep(:delay)"), {"delay": delay})
        with observer_engine.connect() as observer:
            assert observer.execute(text("SELECT xact_start IS NULL FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}).scalar_one()
        with engine.connect() as reused:
            assert reused.execute(text("SELECT pg_backend_pid()")).scalar_one() == pid
            assert reused.execute(text("SELECT current_setting('statement_timeout'), current_setting('lock_timeout')")).one() == defaults
            assert reused.execute(text("SHOW transaction_read_only")).scalar_one() == "off"
    finally:
        engine.dispose()
        observer_engine.dispose()


@pytest.mark.integration
def test_scientific_dependency_refuses_expired_preparation_before_response(
    guarded_database, monkeypatch
):
    engine = create_engine(guarded_database.database_url, pool_size=1, max_overflow=0)
    observer_engine = create_engine(guarded_database.database_url)
    monkeypatch.setattr(database_module, "engine", engine)
    monkeypatch.setattr(database_module, "SCIENTIFIC_READ_TIMEOUT_MS", 50)
    try:
        with engine.connect() as connection:
            pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
        with observer_engine.connect() as observer:
            with pytest.raises(HTTPException) as refused:
                with contextmanager(database_module.get_scientific_db)():
                    sleep(0.06)
            assert observer.execute(text("SELECT xact_start IS NULL FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}).scalar_one()
            with engine.connect() as reused:
                assert reused.execute(text("SELECT pg_backend_pid()")).scalar_one() == pid
                assert reused.execute(text("SHOW transaction_read_only")).scalar_one() == "off"
        assert refused.value.status_code == 503
        assert refused.value.detail == {"code": "scientific_read_unavailable"}
        assert refused.value.headers == {"Cache-Control": "private, no-store", "Retry-After": "1"}
    finally:
        engine.dispose()
        observer_engine.dispose()


def _seed_revision_zero_run(engine) -> tuple[UUID, UUID, UUID]:
    """Create one revision-zero run with one plot-visible measurement."""
    workspace_id = uuid4()
    run_id = uuid4()
    metric_id = uuid4()
    unit_id = uuid4()
    with Session(engine) as db:
        db.add(Unit(id=unit_id, symbol="race", name="Snapshot unit", unit_type="concentration"))
        db.flush()
        db.add_all(
            [
                Workspace(
                    id=workspace_id,
                    slug=f"snapshot-race-{workspace_id.hex}",
                    name="Snapshot race tests",
                ),
                MeasurementType(
                    id=metric_id,
                    code="snapshot_race_metric",
                    name="Snapshot race metric",
                    default_unit_id=unit_id,
                    current_version=1,
                ),
            ]
        )
        db.flush()
        db.add(
            Run(
                id=run_id,
                workspace_id=workspace_id,
                name="Snapshot race run",
                status="completed",
                data_revision=0,
            )
        )
        db.flush()
        db.add(
            Measurement(
                id=uuid4(),
                workspace_id=workspace_id,
                run_id=run_id,
                measurement_type_id=metric_id,
                measurement_type_version=1,
                unit_id=unit_id,
                time_hours=0.0,
                quality="good",
                value_numeric=1.0,
            )
        )
        db.flush()
        establish_scientific_read_fixture(db, run_ids=[run_id])
        db.commit()
    return workspace_id, run_id, metric_id


def _viewer(workspace_id: UUID) -> Principal:
    """Build a viewer whose active workspace owns the race fixture."""
    workspace = WorkspaceAccess(
        id=workspace_id,
        slug=f"snapshot-race-{workspace_id.hex}",
        name="Snapshot race tests",
        role="viewer",
    )
    return Principal(
        id=uuid4(),
        display_name="Snapshot race viewer",
        principal_type="user",
        roles=["viewer"],
        workspaces=[workspace],
        active_workspace=workspace,
    )


@pytest.mark.integration
def test_revision_addressed_read_never_caches_new_rows_under_old_revision(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    wire_response = Response()
    original_run_loader = runs_endpoint._get_scoped_run_or_404

    steps = (
        SessionStep("reader", "revision-zero-visible"),
        SessionStep("writer", "revision-one-committed"),
    )
    try:
        workspace_id, run_id, metric_id = _seed_revision_zero_run(engine)
        actor = _viewer(workspace_id)
        with PostgresSessionBarrier(
            engine,
            session_names=("reader", "writer"),
            steps=steps,
        ) as barrier, scientific_read_session(barrier.session("reader").get_bind()) as snapshot:

            def load_run_then_commit_writer(db, requested_run_id, principal, **kwargs):
                run = original_run_loader(db, requested_run_id, principal, **kwargs)
                barrier.assert_step(
                    "reader",
                    "revision-zero-visible",
                    lambda reader: (snapshot is db, run.data_revision),
                    expected=(True, 0),
                )

                def commit_next_revision(writer: Session) -> int:
                    writer.add(
                        Measurement(
                            id=uuid4(),
                            workspace_id=active_workspace(actor).id,
                            run_id=run_id,
                            measurement_type_id=metric_id,
                            measurement_type_version=1,
                            unit_id=writer.get(MeasurementType, metric_id).default_unit_id,
                            time_hours=1.0,
                            quality="good",
                            value_numeric=2.0,
                        )
                    )
                    [revision] = bump_run_data_revisions(
                        writer,
                        workspace_id=workspace_id,
                        run_ids=[run_id],
                    )
                    establish_scientific_read_fixture(writer, run_ids=[run_id])
                    writer.commit()
                    return revision.data_revision

                barrier.assert_step(
                    "writer",
                    "revision-one-committed",
                    commit_next_revision,
                    expected=1,
                )
                return run

            monkeypatch.setattr(
                runs_endpoint,
                "_get_scoped_run_or_404",
                load_run_then_commit_writer,
            )

            try:
                result = runs_endpoint.get_run_data(
                    series_representation="acquisition-v1",
                    request=MagicMock(spec=Request),
                    run_id=str(run_id),
                    response=wire_response,
                    max_points=1000,
                    quality=None,
                    metrics=None,
                    start_hours=None,
                    end_hours=None,
                    rev="0",
                    catalog=scientific_catalog_fingerprint(snapshot),
                    actor=actor,
                    db=snapshot,
                )
            except HTTPException as exc:
                if exc.status_code != 409:
                    pytest.fail(f"unexpected HTTP {exc.status_code} from revision-addressed read")
                return

            if result.data_revision != 0:
                pytest.fail(f"response carried data_revision {result.data_revision}, expected 0")
            cache_control = wire_response.headers["cache-control"]
            if cache_control != "private, max-age=31536000, immutable":
                pytest.fail(f"unexpected cache-control {cache_control!r}")
            if len(result.variables) != 1:
                pytest.fail(f"expected one variable, got {len(result.variables)}")
            [variable] = result.variables
            if variable.variable_name != "snapshot_race_metric":
                pytest.fail(f"unexpected variable {variable.variable_name!r}")
            assert variable.values == [1.0], (
                "#630 reproduced: revision 0 received revision 1 measurements "
                f"{variable.values!r} under an immutable cache header"
            )
    finally:
        engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("mutated_count", [1, 2])
def test_comparison_revisions_and_rows_share_one_snapshot(guarded_database, monkeypatch, mutated_count):
    engine = create_engine(guarded_database.database_url)
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    try:
        workspace_id, first_id, metric_id = _seed_revision_zero_run(engine)
        second_id = uuid4()
        with Session(engine) as writer:
            writer.add(Run(id=second_id, workspace_id=workspace_id, name="Second", status="completed", data_revision=0))
            writer.flush()
            writer.add(Measurement(id=uuid4(), workspace_id=workspace_id, run_id=second_id, measurement_type_id=metric_id, measurement_type_version=1, unit_id=writer.get(MeasurementType, metric_id).default_unit_id, time_hours=0, value_numeric=1, quality="good"))
            writer.flush()
            establish_scientific_read_fixture(writer, run_ids=[second_id])
            writer.commit()
        original_selector = series_queries.select_retained_measurements

        def select_after_writer_commit(db, actor, **kwargs):
            with Session(engine) as writer:
                for run_id in [first_id, second_id][:mutated_count]:
                    writer.add(RunEvent(id=uuid4(), run_id=run_id, event_type="induction", time_source="manual"))
                    writer.add(Measurement(id=uuid4(), workspace_id=workspace_id, run_id=run_id, measurement_type_id=metric_id, measurement_type_version=1, unit_id=writer.get(MeasurementType, metric_id).default_unit_id, time_hours=1, value_numeric=2, quality="good"))
                bump_run_data_revisions(writer, workspace_id=workspace_id, run_ids=[first_id, second_id][:mutated_count])
                establish_scientific_read_fixture(writer, run_ids=[first_id, second_id][:mutated_count])
                writer.commit()
            return original_selector(db, actor, **kwargs)

        monkeypatch.setattr(series_queries, "select_retained_measurements", select_after_writer_commit)
        with scientific_read_session(engine) as reader:
            pid = reader.execute(text("SELECT pg_backend_pid()")).scalar_one()
            assert reader.execute(text("SHOW transaction_isolation")).scalar_one() == "repeatable read"
            assert reader.execute(text("SHOW transaction_read_only")).scalar_one() == "on"
            result = runs_endpoint.compare_runs(request=MagicMock(spec=Request), comparison=RunComparisonRequest(series_representation="acquisition-v1", run_ids=[str(first_id), str(second_id)]), actor=_viewer(workspace_id), db=reader)
        assert [revision.data_revision for revision in result.input_revisions] == [0, 0]
        assert result.events == {str(first_id): [], str(second_id): []}
        assert [[point.value for point in series.points] for series in result.series] == [[1], [1]]
        with engine.connect() as observer:
            assert observer.execute(text("SELECT xact_start IS NULL FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}).scalar_one()
    finally:
        engine.dispose()


@pytest.mark.integration
def test_immutable_dataset_ignores_descriptive_changes_and_addresses_catalog(guarded_database, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, run_id, metric_id = _seed_revision_zero_run(engine)
        actor = _viewer(workspace_id)

        def read(catalog=None):
            with scientific_read_session(engine) as db:
                wire = Response()
                result = runs_endpoint.get_run_data(series_representation="acquisition-v1", request=MagicMock(spec=Request), run_id=str(run_id),
                    response=wire, max_points=1000, quality=None, rev="0", catalog=catalog, actor=actor, db=db)
                return result, wire

        first, unpinned = read()
        assert unpinned.headers["cache-control"] == "private, no-store"
        before, pinned = read(first.catalog_fingerprint)
        assert pinned.headers["cache-control"] == "private, max-age=31536000, immutable"
        for field, value in [("name", "Renamed"), ("description", "Updated"), ("status", "running"),
                             ("run_metadata", {"incomplete": True, "archive_reason": "notes"})]:
            with Session(engine) as writer:
                setattr(writer.get(Run, run_id), field, value)
                writer.commit()
            after, _ = read(first.catalog_fingerprint)
            assert after.model_dump_json() == before.model_dump_json()
        with Session(engine) as writer:
            writer.get(MeasurementType, metric_id).name = "New catalog label"
            writer.commit()
        with pytest.raises(HTTPException) as mismatch:
            read(first.catalog_fingerprint)
        assert mismatch.value.status_code == 409
        assert mismatch.value.detail["current_data_revision"] == "0"
        assert mismatch.value.detail["current_catalog_fingerprint"] != first.catalog_fingerprint
    finally:
        engine.dispose()


@pytest.mark.integration
def test_dataset_companions_share_curves_revision_and_new_revision_includes_all(guarded_database, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, run_id, metric_id = _seed_revision_zero_run(engine)
        actor = _viewer(workspace_id)
        original_selector = series_queries.select_retained_measurements

        def select_then_publish(db, principal, **kwargs):
            selection = original_selector(db, principal, **kwargs)
            with Session(engine) as writer:
                sample = Sample(id=uuid4(), run_id=run_id, sample_code="new", sample_time_hours=1, time_source="manual")
                writer.add(sample)
                writer.flush()
                metric = writer.get(MeasurementType, metric_id)
                unit = writer.get(Unit, metric.default_unit_id)
                create_assay_result(
                    writer, ctx=AuditContext(actor_name="Snapshot race fixture", source="test"),
                    workspace_id=workspace_id, sample=sample, metric=metric, unit=unit,
                    resolver=UnitResolver([unit]), catalogue_fingerprint=scientific_catalog_fingerprint(writer),
                    value_numeric=2, quality="good",
                )
                writer.add_all([
                    RunEvent(id=uuid4(), run_id=run_id, event_type="induction", time_source="manual"),
                    ProcessPhase(id=uuid4(), run_id=run_id, phase_type="production", start_time_hours=1),
                ])
                bump_run_data_revisions(writer, workspace_id=workspace_id, run_ids=[run_id])
                writer.commit()
            return selection

        monkeypatch.setattr(series_queries, "select_retained_measurements", select_then_publish)
        with scientific_read_session(engine) as reader:
            result = runs_endpoint.get_run_data(series_representation="acquisition-v1", request=MagicMock(spec=Request), run_id=str(run_id), response=Response(),
                max_points=1000, quality=None, rev="0", actor=actor, db=reader)
        assert result.data_revision == 0
        assert result.samples == result.assay_results == result.events == result.phases == []
        monkeypatch.setattr(series_queries, "select_retained_measurements", original_selector)
        with scientific_read_session(engine) as reader:
            current = runs_endpoint.get_run_data(series_representation="acquisition-v1", request=MagicMock(spec=Request), run_id=str(run_id), response=Response(),
                max_points=1000, quality=None, rev="1", actor=actor, db=reader)
        assert current.data_revision == 1
        assert len(current.samples) == len(current.assay_results) == len(current.events) == len(current.phases) == 1
    finally:
        engine.dispose()


@pytest.mark.integration
def test_comparison_pins_inputs_and_has_a_deterministic_fingerprint(guarded_database, monkeypatch):
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, run_id, _ = _seed_revision_zero_run(engine)
        actor = _viewer(workspace_id)
        with scientific_read_session(engine) as reader:
            catalog = scientific_catalog_fingerprint(reader)
        request = RunComparisonRequest(series_representation="acquisition-v1", run_ids=[str(run_id)], expected_revisions=[
            {"run_id": str(run_id), "expected_data_revision": "0"}
        ], expected_catalog_fingerprint=catalog)
        fingerprints = []
        for _ in range(2):
            with scientific_read_session(engine) as reader:
                result = runs_endpoint.compare_runs(request=MagicMock(spec=Request), comparison=request, actor=actor, db=reader)
                fingerprints.append(result.fingerprint)
                assert result.input_revisions[0].data_revision == 0
                assert result.catalog_fingerprint == catalog
        assert fingerprints[0] == fingerprints[1]
        with Session(engine) as writer:
            bump_run_data_revisions(writer, workspace_id=workspace_id, run_ids=[run_id])
            writer.commit()
        selector = MagicMock(side_effect=AssertionError("A mismatched comparison must not read scientific rows"))
        monkeypatch.setattr(series_queries, "select_retained_measurements", selector)
        with scientific_read_session(engine) as reader, pytest.raises(HTTPException) as mismatch:
            runs_endpoint.compare_runs(request=MagicMock(spec=Request), comparison=request, actor=actor, db=reader)
        assert mismatch.value.status_code == 409
        assert mismatch.value.detail["current_revisions"] == [{"run_id": str(run_id), "data_revision": "1"}]
        selector.assert_not_called()
    finally:
        engine.dispose()
