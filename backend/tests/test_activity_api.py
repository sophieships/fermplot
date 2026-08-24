"""Coverage for the workspace daily activity aggregate endpoint."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.endpoints.activity import (
    DEFAULT_ACTIVITY_WINDOW_DAYS,
    MAX_ACTIVITY_WINDOW_DAYS,
    _resolve_window,
    _utc_day,
    get_activity,
    router,
)
from app.core.authorization import require_workspace_viewer
from app.db.seeds.runner import seed_development
from app.db.seeds.workspaces import COMPANY_HISTORY_ID, DEVELOPMENT_SANDBOX_ID
from app.main import app
from app.models.domain import DataSource, IngestionJob, Run, Workspace
from app.schemas.auth import Principal, WorkspaceAccess

# A day the fixture owns outright, far from any seeded demo activity.
BUSY_DAY = datetime(2026, 5, 14, tzinfo=timezone.utc)
QUIET_DAY = BUSY_DAY + timedelta(days=1)
# Above the 200-row page cap the dashboard used to bucket client-side (#534).
BUSY_DAY_RUNS = 205
BUSY_DAY_JOBS = 203
# A deliberately different figure for the neighbouring workspace, so a leak shows up as
# a wrong number rather than a plausible one.
COMPANY_BUSY_RUNS = 17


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


def test_default_window_ends_on_now_and_starts_at_midnight():
    until = datetime(2026, 8, 24, 17, 30, tzinfo=timezone.utc)
    since, resolved_until = _resolve_window(None, until)

    assert resolved_until == until
    assert since == datetime(2026, 8, 11, tzinfo=timezone.utc)
    assert (resolved_until.date() - since.date()).days + 1 == DEFAULT_ACTIVITY_WINDOW_DAYS


def test_offsetless_bounds_are_read_as_utc():
    since, until = _resolve_window(
        datetime(2026, 8, 10, 6, 0),
        datetime(2026, 8, 12, 6, 0),
    )

    assert since == datetime(2026, 8, 10, 6, 0, tzinfo=timezone.utc)
    assert until == datetime(2026, 8, 12, 6, 0, tzinfo=timezone.utc)


def test_offset_bounds_are_converted_rather_than_relabelled():
    since, _ = _resolve_window(
        datetime(2026, 8, 10, 1, 0, tzinfo=timezone(timedelta(hours=2))),
        datetime(2026, 8, 12, tzinfo=timezone.utc),
    )

    # 01:00+02:00 is the previous UTC day, and the buckets are UTC days.
    assert since == datetime(2026, 8, 9, 23, 0, tzinfo=timezone.utc)


def test_inverted_window_is_rejected():
    with pytest.raises(HTTPException) as error:
        _resolve_window(
            datetime(2026, 8, 12, tzinfo=timezone.utc),
            datetime(2026, 8, 10, tzinfo=timezone.utc),
        )

    assert error.value.status_code == 422


def test_window_wider_than_the_cap_is_rejected():
    until = datetime(2026, 8, 24, tzinfo=timezone.utc)
    since = until - timedelta(days=MAX_ACTIVITY_WINDOW_DAYS)

    with pytest.raises(HTTPException) as error:
        _resolve_window(since, until)

    assert error.value.status_code == 422
    # One day narrower is the widest window that is still served.
    assert _resolve_window(since + timedelta(days=1), until)[1] == until


def test_days_are_bucketed_in_utc_not_server_local_time():
    sql = str(
        select(_utc_day(Run.created_at)).compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "timezone('UTC', runs.created_at)" in sql
    assert "AS DATE" in sql


def test_route_is_registered_with_workspace_viewer_and_a_request_for_the_limiter():
    routes = [
        route
        for route in router.routes
        if isinstance(route, APIRoute) and route.path == "/activity" and "GET" in route.methods
    ]

    assert len(routes) == 1
    assert any(dep.call is require_workspace_viewer for dep in routes[0].dependant.dependencies)
    assert routes[0].dependant.request_param_name == "request"


def test_activity_is_reachable_under_the_api_prefix():
    assert "/api/activity" in app.openapi()["paths"]


def _seed_activity_rows(database_url: str) -> None:
    """Two workspaces, one busy day each, both larger than a single API page."""
    engine = create_engine(database_url)
    try:
        with Session(engine) as db:
            seed_development(db)
            for workspace_id, prefix, busy_runs in (
                (DEVELOPMENT_SANDBOX_ID, "Sandbox", BUSY_DAY_RUNS),
                (COMPANY_HISTORY_ID, "Company", COMPANY_BUSY_RUNS),
            ):
                assert db.get(Workspace, workspace_id) is not None
                runs = [
                    Run(
                        id=uuid4(),
                        workspace_id=workspace_id,
                        name=f"{prefix} busy {index}",
                        status="completed",
                        created_at=BUSY_DAY + timedelta(minutes=index),
                    )
                    for index in range(busy_runs)
                ]
                # Newest first, an archived run, and a quiet day: the three shapes the
                # client-side bucketing got wrong.
                runs.append(
                    Run(
                        id=uuid4(),
                        workspace_id=workspace_id,
                        name=f"{prefix} quiet",
                        status="completed",
                        created_at=QUIET_DAY + timedelta(hours=1),
                    )
                )
                runs.append(
                    Run(
                        id=uuid4(),
                        workspace_id=workspace_id,
                        name=f"{prefix} archived",
                        status="archived",
                        created_at=BUSY_DAY + timedelta(hours=2),
                    )
                )
                db.add_all(runs)
                db.flush()

                source = DataSource(
                    id=uuid4(),
                    workspace_id=workspace_id,
                    run_id=runs[0].id,
                    source_type="csv_upload",
                    source_name=f"{prefix}.csv",
                )
                db.add(source)
                db.flush()
                db.add_all(
                    IngestionJob(
                        id=uuid4(),
                        data_source_id=source.id,
                        status="completed",
                        created_at=BUSY_DAY + timedelta(minutes=index),
                    )
                    for index in range(BUSY_DAY_JOBS)
                )
            db.commit()
    finally:
        engine.dispose()


@pytest.mark.integration
def test_activity_counts_a_whole_day_server_side_and_stays_workspace_local(
    guarded_database,
    monkeypatch: pytest.MonkeyPatch,
):
    """A day busier than one page must report its real count, not the page size."""
    monkeypatch.setenv("ENV", "development")
    monkeypatch.setenv("WORKSPACE_ENFORCEMENT_ENABLED", "true")
    _seed_activity_rows(guarded_database.database_url)

    engine = create_engine(guarded_database.database_url)
    try:
        with Session(engine) as db:
            response = get_activity(
                request=MagicMock(spec=Request),
                since=BUSY_DAY,
                until=QUIET_DAY + timedelta(hours=23),
                actor=_actor(DEVELOPMENT_SANDBOX_ID, "development-sandbox"),
                db=db,
            )

            assert [day.day.isoformat() for day in response.days] == [
                BUSY_DAY.date().isoformat(),
                QUIET_DAY.date().isoformat(),
            ]
            # 205, not the 200 a single page could carry, and the archived run is out.
            assert response.days[0].runs == BUSY_DAY_RUNS
            assert response.days[0].ingestions == BUSY_DAY_JOBS
            # The older day is not starved by a newest-first page either.
            assert response.days[1].runs == 1
            assert response.days[1].ingestions == 0

            # A window with nothing in it is still dense, and zero-filled.
            empty = get_activity(
                request=MagicMock(spec=Request),
                since=BUSY_DAY - timedelta(days=3),
                until=BUSY_DAY - timedelta(days=1),
                actor=_actor(DEVELOPMENT_SANDBOX_ID, "development-sandbox"),
                db=db,
            )
            assert [(day.runs, day.ingestions) for day in empty.days] == [(0, 0)] * 3

            # The other workspace's identical fixture never leaks into this one.
            company = get_activity(
                request=MagicMock(spec=Request),
                since=BUSY_DAY,
                until=QUIET_DAY + timedelta(hours=23),
                actor=_actor(COMPANY_HISTORY_ID, "company-history"),
                db=db,
            )
            assert company.days[0].runs == COMPANY_BUSY_RUNS
    finally:
        engine.dispose()
