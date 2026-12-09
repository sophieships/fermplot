"""Database enforcement of curation replay lineage and outcome."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.migration_fixtures import _refused
from tests.migration_fixtures import migrated_engine as migrated_engine

pytestmark = pytest.mark.integration


_WORKSPACE = "INSERT INTO workspaces (id, slug, name) VALUES (:workspace, :slug, 'Outcomes')"
_RUN = (
    "INSERT INTO runs (id, workspace_id, name, status) "
    "VALUES (:run, :workspace, 'curated', 'completed')"
)
_SOURCE = (
    "INSERT INTO data_sources (id, workspace_id, run_id, source_type, source_kind) "
    "VALUES (:source, :workspace, :run, 'csv_upload', 'timeseries')"
)
_JOB = (
    "INSERT INTO ingestion_jobs (id, data_source_id, status, completed_at) "
    "VALUES (:job, :source, 'completed', CURRENT_TIMESTAMP)"
)
_ACTION = (
    "INSERT INTO curation_actions (id, workspace_id, action_type, actor) "
    "VALUES (:action, :workspace, 'mark_invalid', 'curator')"
)
_OUTCOME = (
    "INSERT INTO curation_replay_outcomes "
    "(curation_action_id, workspace_id, data_source_id, ingestion_job_id, outcome, orphan_reason) "
    "VALUES (:action, :workspace, :source, :job, :outcome, :reason)"
)
_REPLAYED = {"outcome": "replayed", "reason": None}


def _owned(connection, slug: str) -> dict:
    ids = {name: uuid4() for name in ("workspace", "run", "source", "job", "action")}
    for statement in (_WORKSPACE, _RUN, _SOURCE, _JOB, _ACTION):
        connection.execute(text(statement), {**ids, "slug": slug})
    return ids


def _outcomes(engine) -> list:
    with engine.connect() as connection:
        return connection.execute(
            text(
                "SELECT curation_action_id, data_source_id, ingestion_job_id, outcome, "
                "orphan_reason FROM curation_replay_outcomes"
            )
        ).all()


def test_curation_replay_outcomes_link_one_workspace_and_require_an_orphan_reason(migrated_engine):
    engine = migrated_engine
    with engine.begin() as connection:
        home, foreign = _owned(connection, "outcomes-a"), _owned(connection, "outcomes-b")

    assert _refused(engine, _OUTCOME, {**home, **_REPLAYED, "action": foreign["action"]}) == (
        "23503",
        "curation_replay_outcomes_curation_action_id_fkey",
    )
    assert _refused(
        engine,
        _OUTCOME,
        {**home, **_REPLAYED, "source": foreign["source"], "job": foreign["job"]},
    ) == ("23503", "curation_replay_outcomes_data_source_id_fkey")
    assert _refused(engine, _OUTCOME, {**home, **_REPLAYED, "job": foreign["job"]}) == (
        "23503",
        "curation_replay_outcomes_ingestion_job_id_fkey",
    )
    for outcome, reason in (("orphaned", None), ("replayed", "target_missing")):
        assert _refused(engine, _OUTCOME, {**home, "outcome": outcome, "reason": reason}) == (
            "23514",
            "chk_curation_replay_outcomes_reason_iff_orphaned",
        )

    with engine.begin() as connection:
        connection.execute(
            text(_OUTCOME), {**home, "outcome": "orphaned", "reason": "target_missing"}
        )
    assert _outcomes(engine) == [
        (home["action"], home["source"], home["job"], "orphaned", "target_missing")
    ]
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM curation_actions WHERE id = :action"), home)
    assert _outcomes(engine) == []
