"""PostgreSQL race coverage for revision-addressed run-data reads."""

from __future__ import annotations

from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.endpoints import runs as runs_endpoint
from app.core.authorization import active_workspace
from app.db.database import scientific_read_session
from app.schemas.runs import RunComparisonRequest
from app.models.domain import Measurement, MeasurementType, Run, Workspace
from app.schemas.auth import Principal, WorkspaceAccess
from app.services.run_data_revisions import bump_run_data_revisions
from tests.postgres_session_barrier import PostgresSessionBarrier, SessionStep


def _seed_revision_zero_run(engine) -> tuple[UUID, UUID, UUID]:
    """Create one revision-zero run with one plot-visible measurement."""
    workspace_id = uuid4()
    run_id = uuid4()
    metric_id = uuid4()
    with Session(engine) as db:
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
                time_hours=0.0,
                quality="good",
                value_numeric=1.0,
            )
        )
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
                    request=MagicMock(spec=Request),
                    run_id=str(run_id),
                    response=wire_response,
                    max_points=1000,
                    quality=None,
                    metrics=None,
                    start_hours=None,
                    end_hours=None,
                    rev="0",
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
            writer.add(Measurement(id=uuid4(), workspace_id=workspace_id, run_id=second_id, measurement_type_id=metric_id, measurement_type_version=1, time_hours=0, value_numeric=1, quality="good"))
            writer.commit()
        original_selector = runs_endpoint.select_retained_measurements

        def select_after_writer_commit(db, actor, **kwargs):
            with Session(engine) as writer:
                for run_id in [first_id, second_id][:mutated_count]:
                    writer.add(Measurement(id=uuid4(), workspace_id=workspace_id, run_id=run_id, measurement_type_id=metric_id, measurement_type_version=1, time_hours=1, value_numeric=2, quality="good"))
                bump_run_data_revisions(writer, workspace_id=workspace_id, run_ids=[first_id, second_id][:mutated_count])
                writer.commit()
            return original_selector(db, actor, **kwargs)

        monkeypatch.setattr(runs_endpoint, "select_retained_measurements", select_after_writer_commit)
        with scientific_read_session(engine) as reader:
            pid = reader.execute(text("SELECT pg_backend_pid()")).scalar_one()
            assert reader.execute(text("SHOW transaction_isolation")).scalar_one() == "repeatable read"
            assert reader.execute(text("SHOW transaction_read_only")).scalar_one() == "on"
            result = runs_endpoint.compare_runs(request=MagicMock(spec=Request), comparison=RunComparisonRequest(run_ids=[str(first_id), str(second_id)]), actor=_viewer(workspace_id), db=reader)
        assert [revision.data_revision for revision in result.input_revisions] == [0, 0]
        assert [[point.value for point in series.points] for series in result.series] == [[1], [1]]
        with engine.connect() as observer:
            assert observer.execute(text("SELECT xact_start IS NULL FROM pg_stat_activity WHERE pid = :pid"), {"pid": pid}).scalar_one()
    finally:
        engine.dispose()
