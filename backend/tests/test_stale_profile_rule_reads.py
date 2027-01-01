"""Report stale channel rules after canonical unit adoption."""

from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.db.adopt_canonical_units import CanonicalUnitPlan, adopt_canonical_units
from app.db.database import engine
from app.models.domain import MeasurementType
from tests.channel_rules_fixtures import apply, rules_upload
from tests.database_synchronization import _count_statements
from tests.source_change_fixtures import _confirm, _review
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    PLAIN_CSV,
    PROFILE_VIEWER,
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


def test_revisions_report_stale_rules_in_a_constant_number_of_queries(client, od_profile):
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

    detail = client.get(f"/api/source-profiles/{profile}/revisions/{first}", headers=headers)
    assert detail.status_code == 200, detail.text
    for row in (*before, detail.json()):
        assert row["stale_rules"] == [
            {
                "channel": "OD 600",
                "metric_id": rule["metric_id"],
                "unit_id": rule["unit_id"],
                "stale": ["metric"],
            }
        ]
        assert row["pinned_source_count"] == 1
    assert [row["id"] for row in before] == [first]
    assert [row["id"] for row in after] == [*reversed(fresh_revisions), first]
    assert len(one_revision) == len(three_revisions)
    assert [(row["stale_rules"], row["pinned_source_count"]) for row in after[:2]] == [([], 0)] * 2


def test_a_viewer_can_page_the_sources_pinned_to_a_stale_revision(client, od_profile, profiling):
    _, _, profile, revision, _, source = od_profile
    _adopt_au()

    viewer = profiling.session(PROFILE_VIEWER)
    path = f"/api/source-profiles/{profile}/revisions/{revision}/sources"
    page = client.get(path, params={"limit": 1}, headers=viewer)
    assert page.status_code == 200, page.text
    assert page.json() == {
        "data_sources": [
            {
                "id": source["data_source_id"],
                "run_id": source["run_id"],
                "run_name": "reader",
                "filename": "reader.csv",
            }
        ],
        "total": 1,
        "limit": 1,
        "offset": 0,
    }
    end = client.get(path, params={"limit": 1, "offset": 1}, headers=viewer)
    assert end.status_code == 200, end.text
    assert end.json() == {"data_sources": [], "total": 1, "limit": 1, "offset": 1}
    run_data = client.get(
        f"/api/runs/{source['run_id']}/data?series_representation=acquisition-v2", headers=viewer
    )
    assert run_data.status_code == 200, run_data.text
    assert run_data.json()["variables"] == []
    assert [
        (row["variable_name"], row["ineligibility_reason"], row["count"])
        for row in run_data.json()["eligibility_exclusions"]
    ] == [("od_600", "unit_evidence_unreviewed", 2)]


def test_withdrawn_source_keeps_upload_history_but_leaves_rule_review(
    client, od_profile, profiling
):
    headers, _, profile, revision, _, source = od_profile
    change = f"/api/data-sources/{source['data_source_id']}/change"
    remove, _ = _review(client, profiling.admin, change)
    _confirm(client, keyed(profiling.admin), change, remove)

    (entry,) = _profile(client, headers, profile)["revisions"]
    assert (entry["source_count"], entry["pinned_source_count"]) == (1, 0)
    path = f"/api/source-profiles/{profile}/revisions/{revision}"
    assert client.get(path, headers=headers).json()["pinned_source_count"] == 0
    page = client.get(f"{path}/sources", headers=headers).json()
    assert page["total"] == 0
    assert page["data_sources"] == []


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

    for pin, source_ids in ((revision, remaining), (fresh, [first["data_source_id"]])):
        listed = client.get(
            f"/api/source-profiles/{profile}/revisions/{pin}/sources", headers=headers
        )
        assert listed.status_code == 200, listed.text
        assert [row["id"] for row in listed.json()["data_sources"]] == source_ids
