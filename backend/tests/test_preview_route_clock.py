"""The preview route waits and releases on the database deadline, not the host's clock."""

from time import monotonic

import pytest
from starlette.requests import Request

from tests.preview_fixtures import (
    _consume_on_first_poll,
    _post,
)
from tests.preview_fixtures import (
    previewable as previewable,
)
from tests.preview_fixtures import (
    unanswered_budget as unanswered_budget,
)
from tests.response_fixtures import (
    APPLICATION_CLOCK_SKEW,
    skewed_application_clock,
)
from tests.response_fixtures import (
    responses as responses,
)

pytestmark = [pytest.mark.core, pytest.mark.integration]

GIVE_UP_SECONDS = 15


def test_a_host_clock_ahead_still_releases_a_prepared_preview(previewable, monkeypatch, tmp_path):
    skewed_application_clock(monkeypatch)
    _consume_on_first_poll(monkeypatch, previewable, tmp_path)
    response = _post(previewable)
    assert response.status_code == 200, response.text
    assert response.json()["kind"] == "response_preview"


def test_a_host_clock_behind_refuses_an_unclaimed_preview_at_the_real_deadline(
    previewable, monkeypatch, unanswered_budget
):
    skewed_application_clock(monkeypatch, skew=-APPLICATION_CLOCK_SKEW)
    give_up = monotonic() + GIVE_UP_SECONDS

    async def gone_after_the_give_up(_request):
        return monotonic() >= give_up

    monkeypatch.setattr(Request, "is_disconnected", gone_after_the_give_up)
    response = _post(previewable)
    assert response.json()["detail"] == {"code": "preview_runtime_unavailable"}
