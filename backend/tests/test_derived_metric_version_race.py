"""PostgreSQL race coverage for derived-metric version allocation."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.domain import AnalysisResult, AnalysisRun, Run, Workspace
from app.services.derived_metrics import DerivedMetricService
from tests.database_synchronization import wait_for_blocked_session

pytestmark = pytest.mark.integration


def _seed_analysis_run(engine) -> UUID:
    """Create one completed analysis run with a single growth-rate result."""
    workspace_id = uuid4()
    run_id = uuid4()
    analysis_run_id = uuid4()
    with Session(engine) as db:
        db.add(
            Workspace(
                id=workspace_id,
                slug=f"derived-race-{workspace_id.hex}",
                name="Derived metric race tests",
            )
        )
        db.flush()
        db.add(
            Run(
                id=run_id,
                workspace_id=workspace_id,
                name="Derived metric race run",
                status="completed",
            )
        )
        db.flush()
        db.add(
            AnalysisRun(
                id=analysis_run_id,
                workspace_id=workspace_id,
                run_id=run_id,
                analysis_type="growth_yield_productivity_peak",
                method_version="bioprocess-calculator:v2",
                input_measurement_ids=[],
                quality_filter=["good"],
                status="completed",
            )
        )
        db.flush()
        db.add(
            AnalysisResult(
                id=uuid4(),
                analysis_run_id=analysis_run_id,
                result_type="growth_rate",
                variable_code="biomass",
                variable_display_name="Biomass",
                scalar_outputs={"growth_rate": 0.42},
                warnings=[],
            )
        )
        db.commit()
    return analysis_run_id


def _materialize(db: Session, analysis_run_id: UUID, *, commit: bool) -> list[int]:
    """Materialize the analysis run on ``db`` and return the versions it allocated."""
    metrics = DerivedMetricService().materialize_analysis_run(
        db,
        analysis_run=db.get(AnalysisRun, analysis_run_id),
        lineage_hash="race-hash",
        commit=commit,
    )
    return [metric.version for metric in metrics]


def _materialize_in_own_session(engine, analysis_run_id: UUID) -> list[int]:
    """Materialize and commit on a fresh session, as a concurrent request would."""
    with Session(engine) as db:
        return _materialize(db, analysis_run_id, commit=True)


def test_concurrent_materializations_of_one_key_take_successive_versions_without_colliding(
    guarded_database, caplog: pytest.LogCaptureFixture
):
    engine = create_engine(guarded_database.database_url)
    try:
        analysis_run_id = _seed_analysis_run(engine)
        caplog.set_level(logging.INFO, logger="app.services.derived_metrics")

        with ThreadPoolExecutor(max_workers=1) as executor, Session(engine) as first:
            first_versions = _materialize(first, analysis_run_id, commit=False)
            second = executor.submit(_materialize_in_own_session, engine, analysis_run_id)
            wait_for_blocked_session(first)
            first.commit()
            second_versions = second.result(timeout=30)

        assert (first_versions, second_versions) == ([1], [2])
        assert "Recovered derived-metric version collision on retry" not in caplog.messages
    finally:
        engine.dispose()
