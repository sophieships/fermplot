"""PostgreSQL race coverage for revision-addressed run-data reads."""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from time import sleep
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.admission import get_scientific_db
from app.api.endpoints import runs as runs_endpoint
from app.auth import active_workspace
from app.core.request_logging import RequestIdFilter
from app.db import database as database_module
from app.db import transaction_budget as budget_module
from app.db.database import ScientificReadUnavailable, scientific_read_session
from app.models.domain import (
    MeasurementType,
    ProcessPhase,
    Run,
    RunEvent,
    Sample,
    Unit,
)
from app.schemas.runs import RunComparisonRequest
from app.services import series_queries
from app.services.run_comparison import ComparisonRevisionMismatch
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.sample_writes import create_assay_result
from app.services.scientific_catalog import (
    run_data_catalog_fingerprint,
    scientific_catalog_fingerprint,
    unit_evidence_fingerprints,
)
from app.services.unit_resolution import UnitResolver
from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep
from tests.scientific_read_fixtures import (
    FixtureReading,
    establish_scientific_read_fixture,
    revision_zero_viewer,
    seed_revision_zero_run,
)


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
@pytest.mark.parametrize(
    ("statement_ms", "total_ms", "elapsed"),
    [(50, 500, None), (500, 250, 0.1875)],
    ids=["statement-budget", "transaction-budget"],
)
def test_scientific_timeout_closes_snapshot_and_restores_reused_connection(
    guarded_database, monkeypatch, statement_ms, total_ms, elapsed
):
    clock = [0.0]
    monkeypatch.setattr(budget_module, "monotonic", lambda: clock[0])
    monkeypatch.setattr(database_module, "SCIENTIFIC_STATEMENT_TIMEOUT_MS", statement_ms)
    monkeypatch.setattr(database_module, "SCIENTIFIC_READ_TIMEOUT_MS", total_ms)
    engine = create_engine(guarded_database.database_url, pool_size=1, max_overflow=0)
    observer_engine = create_engine(guarded_database.database_url)
    try:
        with engine.connect() as connection:
            pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
            defaults = connection.execute(
                text("SELECT current_setting('statement_timeout'), current_setting('lock_timeout')")
            ).one()
        with ExitStack() as snapshot:
            reader = snapshot.enter_context(scientific_read_session(engine))
            if elapsed is not None:
                assert reader.scalar(text("SELECT 1")) == 1
                clock[0] = elapsed
            with pytest.raises(ScientificReadUnavailable):
                with snapshot.pop_all():
                    reader.execute(text("SELECT pg_sleep(0.15)"))
        with observer_engine.connect() as observer:
            assert observer.execute(
                text("SELECT xact_start IS NULL FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": pid},
            ).scalar_one()
        with engine.connect() as reused:
            assert reused.execute(text("SELECT pg_backend_pid()")).scalar_one() == pid
            assert (
                reused.execute(
                    text(
                        "SELECT current_setting('statement_timeout'), current_setting('lock_timeout')"
                    )
                ).one()
                == defaults
            )
            assert reused.execute(text("SHOW transaction_read_only")).scalar_one() == "off"
    finally:
        engine.dispose()
        observer_engine.dispose()


@pytest.mark.integration
def test_scientific_dependency_refuses_expired_preparation_before_response(
    guarded_database, monkeypatch, caplog
):
    engine = create_engine(guarded_database.database_url, pool_size=1, max_overflow=0)
    observer_engine = create_engine(guarded_database.database_url)
    monkeypatch.setattr(database_module, "SCIENTIFIC_READ_TIMEOUT_MS", 50)
    try:
        with engine.connect() as connection:
            pid = connection.execute(text("SELECT pg_backend_pid()")).scalar_one()
        with observer_engine.connect() as observer:
            with pytest.raises(ScientificReadUnavailable) as refused:
                with contextmanager(get_scientific_db)(Request({"type": "http"}), Session(engine)):
                    sleep(0.06)
            assert observer.execute(
                text("SELECT xact_start IS NULL FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": pid},
            ).scalar_one()
            with engine.connect() as reused:
                assert reused.execute(text("SELECT pg_backend_pid()")).scalar_one() == pid
                assert reused.execute(text("SHOW transaction_read_only")).scalar_one() == "off"
        assert refused.value.status == 503
        assert refused.value.detail == {"code": "scientific_read_unavailable"}
        assert refused.value.headers == {"Cache-Control": "private, no-store", "Retry-After": "1"}
        assert "phase=commit cause=transaction_budget sqlstate=none" in caplog.text
    finally:
        engine.dispose()
        observer_engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("pool_size", "statement_ms", "diagnostic"),
    [
        (1, 5000, "phase=checkout cause=pool_timeout sqlstate=none"),
        (2, 100, "phase=read cause=statement_timeout sqlstate=57014"),
        (2, 5000, "phase=read cause=lock_timeout sqlstate=55P03"),
    ],
)
def test_run_data_logs_the_failed_wait_and_returns_a_retryable_refusal(
    guarded_database, api_client, monkeypatch, caplog, pool_size, statement_ms, diagnostic
):
    monkeypatch.setattr(caplog.handler, "filters", [*caplog.handler.filters, RequestIdFilter()])
    engine = create_engine(
        guarded_database.database_url, pool_size=pool_size, max_overflow=0, pool_timeout=0
    )
    try:
        workspace_id, run_id, _ = seed_revision_zero_run(engine)
        client = api_client(authorization=revision_zero_viewer(workspace_id), db=Session(engine))
        path = f"/api/runs/{run_id}/data?series_representation=acquisition-v2"
        # With two connections the reader reaches the table lock. With one it waits at checkout.
        with engine.begin() as blocker, monkeypatch.context() as wait:
            blocker.execute(text("LOCK TABLE runs IN ACCESS EXCLUSIVE MODE"))
            wait.setattr(database_module, "SCIENTIFIC_STATEMENT_TIMEOUT_MS", statement_ms)
            refused = client.get(path)

        assert refused.status_code == 503
        assert refused.json() == {"detail": {"code": "scientific_read_unavailable"}}
        assert refused.headers["cache-control"] == "private, no-store"
        assert refused.headers["retry-after"] == "1"
        (record,) = [r for r in caplog.records if r.name == "app.db.database"]
        assert record.request_id == refused.headers["X-Request-ID"]
        assert "operation=/api/runs/{run_id}/data" in record.getMessage()
        assert diagnostic in record.getMessage()
        assert str(run_id) not in record.getMessage()
        assert "SELECT" not in record.getMessage()
        assert record.exc_info is None
        assert client.get(path).status_code == 200
    finally:
        engine.dispose()


@pytest.mark.integration
def test_revision_addressed_read_never_caches_new_rows_under_old_revision(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("IMAGE_TAG", "sha-race")
    engine = create_engine(guarded_database.database_url)
    wire_response = Response()
    original_run_loader = runs_endpoint._get_scoped_run_or_404

    steps = (
        SessionStep("reader", "revision-zero-visible"),
        SessionStep("writer", "revision-one-committed"),
    )
    try:
        workspace_id, run_id, metric_id = seed_revision_zero_run(engine)
        actor = revision_zero_viewer(workspace_id)
        with (
            PostgresSessionBarrier(
                engine,
                session_names=("reader", "writer"),
                steps=steps,
            ) as barrier,
            scientific_read_session(barrier.session("reader").get_bind()) as snapshot,
        ):

            def load_run_then_commit_writer(db, requested_run_id, principal, **kwargs):
                run = original_run_loader(db, requested_run_id, principal, **kwargs)
                barrier.assert_step(
                    "reader",
                    "revision-zero-visible",
                    lambda reader: (snapshot is db, run.data_revision),
                    expected=(True, 0),
                )

                def commit_next_revision(writer: Session) -> int:
                    establish_scientific_read_fixture(
                        writer,
                        readings=[
                            FixtureReading(
                                workspace_id=active_workspace(actor).id,
                                run_id=run_id,
                                measurement_type_id=metric_id,
                                measurement_type_version=1,
                                unit_id=writer.get_one(MeasurementType, metric_id).default_unit_id,
                                time_hours=1.0,
                                quality="good",
                                value_numeric=2.0,
                            )
                        ],
                    )
                    [revision] = bump_run_data_revisions(
                        writer,
                        workspace_id=workspace_id,
                        run_ids=[run_id],
                    )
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
                    series_representation="acquisition-v2",
                    request=MagicMock(spec=Request),
                    run_id=str(run_id),
                    response=wire_response,
                    max_points=1000,
                    quality=None,
                    metrics=None,
                    start_hours=None,
                    end_hours=None,
                    rev="0",
                    catalog=run_data_catalog_fingerprint(snapshot),
                    release="sha-race",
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
def test_comparison_revisions_and_rows_share_one_snapshot(
    guarded_database, monkeypatch, mutated_count
):
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, first_id, metric_id = seed_revision_zero_run(engine)
        second_id = uuid4()
        with Session(engine) as writer:
            writer.add(
                Run(
                    id=second_id,
                    workspace_id=workspace_id,
                    name="Second",
                    status="completed",
                    data_revision=0,
                )
            )
            writer.flush()
            establish_scientific_read_fixture(
                writer,
                readings=[
                    FixtureReading(
                        workspace_id=workspace_id,
                        run_id=second_id,
                        measurement_type_id=metric_id,
                        measurement_type_version=1,
                        unit_id=writer.get_one(MeasurementType, metric_id).default_unit_id,
                        time_hours=0,
                        value_numeric=1,
                        quality="good",
                    )
                ],
            )
            writer.commit()
        original_selector = series_queries.read_channel_series

        def select_after_writer_commit(db, actor, **kwargs):
            with Session(engine) as writer:
                new_readings = []
                for run_id in [first_id, second_id][:mutated_count]:
                    writer.add(
                        RunEvent(
                            id=uuid4(), run_id=run_id, event_type="induction", time_source="manual"
                        )
                    )
                    new_readings.append(
                        FixtureReading(
                            workspace_id=workspace_id,
                            run_id=run_id,
                            measurement_type_id=metric_id,
                            measurement_type_version=1,
                            unit_id=writer.get_one(MeasurementType, metric_id).default_unit_id,
                            time_hours=1,
                            value_numeric=2,
                            quality="good",
                        )
                    )
                bump_run_data_revisions(
                    writer, workspace_id=workspace_id, run_ids=[first_id, second_id][:mutated_count]
                )
                establish_scientific_read_fixture(writer, readings=new_readings)
                writer.commit()
            return original_selector(db, actor, **kwargs)

        monkeypatch.setattr(series_queries, "read_channel_series", select_after_writer_commit)
        with scientific_read_session(engine) as reader:
            pid = reader.execute(text("SELECT pg_backend_pid()")).scalar_one()
            assert (
                reader.execute(text("SHOW transaction_isolation")).scalar_one() == "repeatable read"
            )
            assert reader.execute(text("SHOW transaction_read_only")).scalar_one() == "on"
            result = runs_endpoint.compare_runs(
                request=MagicMock(spec=Request),
                comparison=RunComparisonRequest(
                    series_representation="acquisition-v2", run_ids=[str(first_id), str(second_id)]
                ),
                actor=revision_zero_viewer(workspace_id),
                db=reader,
            )
        assert [revision.data_revision for revision in result.input_revisions] == [0, 0]
        assert result.events == {str(first_id): [], str(second_id): []}
        assert [series.values for series in result.series] == [[1], [1]]
        with engine.connect() as observer:
            assert observer.execute(
                text("SELECT xact_start IS NULL FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": pid},
            ).scalar_one()
    finally:
        engine.dispose()


@pytest.mark.integration
def test_dataset_companions_share_curves_revision_and_new_revision_includes_all(
    guarded_database, monkeypatch
):
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, run_id, metric_id = seed_revision_zero_run(engine)
        actor = revision_zero_viewer(workspace_id)
        original_selector = series_queries.read_channel_series

        def select_then_publish(db, principal, **kwargs):
            selection = original_selector(db, principal, **kwargs)
            with Session(engine) as writer:
                sample = Sample(
                    id=uuid4(),
                    run_id=run_id,
                    sample_code="new",
                    sample_time_hours=1,
                    time_source="manual",
                )
                writer.add(sample)
                writer.flush()
                metric = writer.get_one(MeasurementType, metric_id)
                unit = writer.get_one(Unit, metric.default_unit_id)
                create_assay_result(
                    writer,
                    workspace_id=workspace_id,
                    sample=sample,
                    metric=metric,
                    unit=unit,
                    resolver=UnitResolver([unit]),
                    catalogue_fingerprint=unit_evidence_fingerprints(writer)[str(metric.id)],
                    value_numeric=2,
                    quality="good",
                )
                writer.add_all(
                    [
                        RunEvent(
                            id=uuid4(), run_id=run_id, event_type="induction", time_source="manual"
                        ),
                        ProcessPhase(
                            id=uuid4(), run_id=run_id, phase_type="production", start_time_hours=1
                        ),
                    ]
                )
                bump_run_data_revisions(writer, workspace_id=workspace_id, run_ids=[run_id])
                writer.commit()
            return selection

        monkeypatch.setattr(series_queries, "read_channel_series", select_then_publish)
        with scientific_read_session(engine) as reader:
            result = runs_endpoint.get_run_data(
                series_representation="acquisition-v2",
                request=MagicMock(spec=Request),
                run_id=str(run_id),
                response=Response(),
                max_points=1000,
                quality=None,
                rev="0",
                actor=actor,
                db=reader,
            )
        assert result.data_revision == 0
        assert result.samples == result.assay_results == result.events == result.phases == []
        monkeypatch.setattr(series_queries, "read_channel_series", original_selector)
        with scientific_read_session(engine) as reader:
            current = runs_endpoint.get_run_data(
                series_representation="acquisition-v2",
                request=MagicMock(spec=Request),
                run_id=str(run_id),
                response=Response(),
                max_points=1000,
                quality=None,
                rev="1",
                actor=actor,
                db=reader,
            )
        assert current.data_revision == 1
        assert (
            len(current.samples)
            == sum(len(group.ids) for group in current.assay_results)
            == len(current.events)
            == len(current.phases)
            == 1
        )
    finally:
        engine.dispose()


@pytest.mark.integration
def test_comparison_pins_inputs_and_has_a_deterministic_fingerprint(guarded_database, monkeypatch):
    engine = create_engine(guarded_database.database_url)
    try:
        workspace_id, run_id, _ = seed_revision_zero_run(engine)
        actor = revision_zero_viewer(workspace_id)
        with scientific_read_session(engine) as reader:
            catalog = scientific_catalog_fingerprint(reader)
        request = RunComparisonRequest(
            series_representation="acquisition-v2",
            run_ids=[str(run_id)],
            expected_revisions=[{"run_id": str(run_id), "expected_data_revision": "0"}],
            expected_catalog_fingerprint=catalog,
        )
        fingerprints = []
        for _ in range(2):
            with scientific_read_session(engine) as reader:
                result = runs_endpoint.compare_runs(
                    request=MagicMock(spec=Request), comparison=request, actor=actor, db=reader
                )
                fingerprints.append(result.fingerprint)
                assert result.input_revisions[0].data_revision == 0
                assert result.catalog_fingerprint == catalog
        assert fingerprints[0] == fingerprints[1]
        with Session(engine) as writer:
            bump_run_data_revisions(writer, workspace_id=workspace_id, run_ids=[run_id])
            writer.commit()
        selector = MagicMock(
            side_effect=AssertionError("A mismatched comparison must not read scientific rows")
        )
        monkeypatch.setattr(series_queries, "read_channel_series", selector)
        with (
            scientific_read_session(engine) as reader,
            pytest.raises(ComparisonRevisionMismatch) as mismatch,
        ):
            runs_endpoint.compare_runs(
                request=MagicMock(spec=Request), comparison=request, actor=actor, db=reader
            )
        assert mismatch.value.status == 409
        assert mismatch.value.detail == {
            "code": "comparison_revision_mismatch",
            "current_revisions": [{"run_id": str(run_id), "data_revision": "1"}],
            "current_catalog_fingerprint": catalog,
        }
        selector.assert_not_called()
    finally:
        engine.dispose()
