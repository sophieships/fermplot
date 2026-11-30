"""Recent activity collapses bulk loads into one event and stays workspace-local."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.endpoints.activity import get_activity
from app.models.domain import AnalysisRun, Run, Workspace
from app.schemas.auth import Principal, WorkspaceAccess

LOAD_START = datetime(2026, 5, 14, 9, 0, tzinfo=timezone.utc)
SANDBOX_ID = uuid4()
OTHER_ID = uuid4()


def _actor(workspace_id: UUID, slug: str) -> Principal:
    access = WorkspaceAccess(id=workspace_id, slug=slug, name=slug, role="viewer")
    return Principal(
        id=UUID("00000000-0000-0000-0000-000000000301"),
        display_name="Activity Viewer",
        principal_type="user",
        roles=[],
        workspaces=[access],
        active_workspace=access,
    )


def _analysis(workspace_id: UUID, created_at: datetime, run_id: UUID | None = None) -> AnalysisRun:
    return AnalysisRun(
        id=uuid4(),
        workspace_id=workspace_id,
        run_id=run_id,
        analysis_type="kinetics",
        method_version="1",
        status="completed",
        created_at=created_at,
    )


@pytest.fixture
def db(guarded_database):
    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as session:
            session.add_all(
                [
                    Workspace(id=SANDBOX_ID, slug=str(SANDBOX_ID), name="Activity fixture"),
                    Workspace(id=OTHER_ID, slug=str(OTHER_ID), name="Other activity fixture"),
                ]
            )
            session.flush()
            yield session
            session.rollback()
    finally:
        engine.dispose()


@pytest.mark.integration
def test_a_bulk_load_is_one_event_and_single_rows_keep_their_run(db: Session):
    late_run_id = uuid4()
    db.add_all(
        Run(
            id=uuid4(),
            workspace_id=SANDBOX_ID,
            name=f"corpus {index}",
            status="completed",
            created_at=LOAD_START + timedelta(seconds=10 * index),
        )
        for index in range(180)
    )
    db.add_all(
        [
            Run(
                id=late_run_id,
                workspace_id=SANDBOX_ID,
                name="Late run",
                status="completed",
                created_at=LOAD_START + timedelta(hours=2),
            ),
            Run(
                id=uuid4(),
                workspace_id=SANDBOX_ID,
                name="Archived run",
                status="archived",
                created_at=LOAD_START + timedelta(hours=3),
            ),
            Run(
                id=uuid4(),
                workspace_id=OTHER_ID,
                name="Other workspace run",
                status="completed",
                created_at=LOAD_START + timedelta(hours=6),
            ),
        ]
    )
    db.flush()
    db.add_all(
        [
            _analysis(SANDBOX_ID, LOAD_START + timedelta(hours=1)),
            _analysis(SANDBOX_ID, LOAD_START + timedelta(hours=1, minutes=5)),
            _analysis(SANDBOX_ID, LOAD_START + timedelta(hours=5), late_run_id),
        ]
    )
    db.flush()

    response = get_activity(
        request=MagicMock(spec=Request),
        limit=6,
        actor=_actor(SANDBOX_ID, "sandbox"),
        db=db,
    )

    assert [
        (event.kind, event.count, event.latest_at, event.earliest_at, event.run_id, event.label)
        for event in response.events
    ] == [
        (
            "analyses",
            1,
            datetime(2026, 5, 14, 14, 0, tzinfo=timezone.utc),
            datetime(2026, 5, 14, 14, 0, tzinfo=timezone.utc),
            str(late_run_id),
            "kinetics",
        ),
        (
            "runs",
            1,
            datetime(2026, 5, 14, 11, 0, tzinfo=timezone.utc),
            datetime(2026, 5, 14, 11, 0, tzinfo=timezone.utc),
            str(late_run_id),
            "Late run",
        ),
        (
            "analyses",
            2,
            datetime(2026, 5, 14, 10, 5, tzinfo=timezone.utc),
            datetime(2026, 5, 14, 10, 0, tzinfo=timezone.utc),
            None,
            None,
        ),
        (
            "runs",
            180,
            datetime(2026, 5, 14, 9, 29, 50, tzinfo=timezone.utc),
            datetime(2026, 5, 14, 9, 0, tzinfo=timezone.utc),
            None,
            None,
        ),
    ]

    newest_two = get_activity(
        request=MagicMock(spec=Request),
        limit=2,
        actor=_actor(SANDBOX_ID, "sandbox"),
        db=db,
    )
    assert [(event.kind, event.label) for event in newest_two.events] == [
        ("analyses", "kinetics"),
        ("runs", "Late run"),
    ]


@pytest.mark.integration
def test_runs_an_hour_apart_across_the_autumn_clock_change_are_two_events(db: Session):
    # 01:30 PDT and 01:30 PST on 1 Nov 2026 share a wall-clock time but are an hour apart.
    db.execute(text("SET TIME ZONE 'America/Los_Angeles'"))
    db.add_all(
        [
            Run(
                id=uuid4(),
                workspace_id=SANDBOX_ID,
                name=name,
                status="completed",
                created_at=created_at,
            )
            for name, created_at in [
                ("Before the change", datetime(2026, 11, 1, 8, 30, tzinfo=timezone.utc)),
                ("After the change", datetime(2026, 11, 1, 9, 30, tzinfo=timezone.utc)),
            ]
        ]
    )
    db.flush()

    response = get_activity(
        request=MagicMock(spec=Request),
        limit=6,
        actor=_actor(SANDBOX_ID, "sandbox"),
        db=db,
    )

    assert [(event.label, event.count, event.latest_at) for event in response.events] == [
        ("After the change", 1, datetime(2026, 11, 1, 9, 30, tzinfo=timezone.utc)),
        ("Before the change", 1, datetime(2026, 11, 1, 8, 30, tzinfo=timezone.utc)),
    ]
