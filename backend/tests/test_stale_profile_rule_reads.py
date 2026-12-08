"""Report stale channel rules after canonical unit adoption."""

from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.db.adopt_canonical_units import CanonicalUnitPlan, adopt_canonical_units
from app.db.database import engine
from app.models.domain import MeasurementType
from tests.channel_rules_fixtures import apply, rules_upload
from tests.database_synchronization import _count_statements
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    PLAIN_CSV,
    _approved_revision,
    _ingest,
    _plain_upload,
    _profile,
    _staged,
    metric_rule,
)
from tests.upload_fixtures import previewing as previewing
from tests.upload_fixtures import profiling as profiling

pytestmark = pytest.mark.integration


@pytest.fixture
def od_profile(profiling, client):
    headers = profiling.session()
    rule = metric_rule("od_600", "AU")
    with Session(engine) as db:
        assert db.get_one(MeasurementType, UUID(rule["metric_id"])).default_unit_id is None
    staged = _staged(client, headers, "reader.csv", PLAIN_CSV)
    profile, revision = _approved_revision(client, headers, staged, channels={"OD 600": rule})
    response = rules_upload(client, headers, revision, PLAIN_CSV)
    assert response.status_code == 202, response.text
    _ingest()
    return headers, staged, profile, revision, rule, response.json()


def _adopt_au():
    with Session(engine) as db:
        plan = CanonicalUnitPlan(workspace_scope="all", units={"od_600": "AU"})
        adopt_canonical_units(db, plan, actor="Rule read test", apply=True)
        db.commit()


@pytest.mark.parametrize("detail", [False, True], ids=["profile", "revision"])
def test_a_revision_reports_the_stale_rule_and_its_pinned_source_count(client, od_profile, detail):
    headers, _, profile, revision, rule, _ = od_profile
    _adopt_au()

    path = f"/api/source-profiles/{profile}"
    response = client.get(f"{path}/revisions/{revision}" if detail else path, headers=headers)
    assert response.status_code == 200, response.text
    row = response.json() if detail else response.json()["revisions"][0]
    assert row["stale_rules"] == [
        {
            "channel": "OD 600",
            "metric_id": rule["metric_id"],
            "unit_id": rule["unit_id"],
            "stale": ["metric"],
        }
    ]
    assert row["pinned_source_count"] == 1


def test_profile_query_count_stays_constant_as_revisions_are_added(client, od_profile):
    headers, staged, profile, first, rule, _ = od_profile
    _adopt_au()

    with _count_statements(engine) as one_revision:
        before = _profile(client, headers, profile)["revisions"]
    fresh_revisions = []
    for _ in range(2):
        _, revision = _approved_revision(
            client, headers, staged, profile_id=profile, channels={"OD 600": rule}
        )
        fresh_revisions.append(revision)
    with _count_statements(engine) as three_revisions:
        after = _profile(client, headers, profile)["revisions"]

    assert [row["id"] for row in before] == [first]
    assert [row["id"] for row in after] == [*reversed(fresh_revisions), first]
    assert len(one_revision) == len(three_revisions)
    assert [(row["stale_rules"], row["pinned_source_count"]) for row in after[:2]] == [([], 0)] * 2


def test_the_run_checks_each_current_rules_pin_once_per_page(client, od_profile):
    headers, staged, profile, revision, rule, first = od_profile
    run_id = first["run_id"]
    remaining = []
    for content in (b"Time (h),OD 600\n0,0.3\n1,0.4\n", b"Time (h),OD 600\n0,0.5\n1,0.6\n"):
        response = _plain_upload(
            client,
            headers=keyed(headers),
            content=content,
            filename="reader.csv",
            run_id=run_id,
            source_profile_revision_id=revision,
        )
        assert response.status_code == 202, response.text
        remaining.append(response.json()["data_source_id"])
        _ingest()
    _adopt_au()
    _, fresh = _approved_revision(
        client, headers, staged, profile_id=profile, channels={"OD 600": rule}
    )
    moved = apply(client, headers, first["data_source_id"], fresh)
    assert moved.status_code == 202, moved.text

    path = f"/api/runs/{run_id}/data-sources"
    with _count_statements(engine) as one_source:
        single = client.get(path, params={"limit": 1}, headers=headers)
    with _count_statements(engine) as two_sources:
        partial = client.get(path, params={"limit": 2}, headers=headers)
    with _count_statements(engine) as three_sources:
        full = client.get(path, headers=headers)

    assert (single.status_code, partial.status_code, full.status_code) == (200, 200, 200)
    assert len(one_source) == len(two_sources) == len(three_sources)
    rows = full.json()["data_sources"]
    assert [(row["id"], row["channel_rules_revision_id"], row["rules_stale"]) for row in rows] == [
        (first["data_source_id"], fresh, False),
        (remaining[0], revision, True),
        (remaining[1], revision, True),
    ]
    assert rows[0]["source_profile"]["revision"]["id"] == revision
    assert [
        (row["source_count"], row["pinned_source_count"])
        for row in _profile(client, headers, profile)["revisions"]
    ] == [(0, 1), (3, 2)]
