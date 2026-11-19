"""The worker's job loops time a claim by the database's remaining time."""

from dataclasses import replace
from datetime import datetime, timedelta
from time import monotonic

import pytest

from app.core import clock
from app.schemas.response_preview import PreviewChildFailure
from app.services import response_preview
from app.workers.job_queue import JobRefused
from app.workers.job_threads import PreviewLoop
from tests.preview_fixtures import _admit
from tests.preview_fixtures import previewable as previewable
from tests.response_fixtures import HOST, _queued_jobs, response_job_loop, response_kind
from tests.response_fixtures import responses as responses

pytestmark = [pytest.mark.core, pytest.mark.integration]

AHEAD = timedelta(hours=1)
WALL_SECONDS = 180


class _AheadClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return super().now(tz) + AHEAD


def _remaining_seconds(monkeypatch, loop, seen):
    with monkeypatch.context() as patch:
        patch.setattr(clock, "datetime", _AheadClock)
        assert loop.run_once()
    (remaining,) = seen
    return remaining


def test_a_response_job_runs_for_the_database_remaining_time(responses, monkeypatch, tmp_path):
    client, engine, _, catalogue = responses
    _queued_jobs(client, engine, catalogue, runs=1)
    seen = []

    def body(_claim, *, stop, wall_deadline_monotonic):
        seen.append(wall_deadline_monotonic - monotonic())
        raise JobRefused("internal_error")

    kind = response_kind(
        wall_deadline_seconds=WALL_SECONDS, sql_deadline_seconds=WALL_SECONDS,
        lease_seconds=WALL_SECONDS,
    )
    loop = response_job_loop(engine, tmp_path, body, kind=kind)

    assert WALL_SECONDS - 30 < _remaining_seconds(monkeypatch, loop, seen) <= WALL_SECONDS


def test_a_preview_runs_for_the_database_remaining_time(previewable, monkeypatch):
    budget = replace(response_preview._POLICY, wall_deadline_seconds=WALL_SECONDS)
    monkeypatch.setattr(response_preview, "_POLICY", budget)
    _admit(previewable)
    seen = []

    def body(_claim, *, stop, deadline_monotonic):
        seen.append(deadline_monotonic - monotonic())
        return PreviewChildFailure(code="preview_cancelled")

    loop = PreviewLoop(previewable.engine, host=HOST, start_ticks=0, body=body)

    assert WALL_SECONDS - 30 < _remaining_seconds(monkeypatch, loop, seen) <= WALL_SECONDS
