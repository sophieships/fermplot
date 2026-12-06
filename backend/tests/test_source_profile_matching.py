"""A staged file matched to the workspace's reviewed layouts, and an upload under the match (#2041)."""

from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.db.database import engine
from app.models.domain import DataSource, IngestionJob, MeasurementType, SourceProfileRevision
from app.services import profile_matching
from tests.layout_profile_fixtures import HOURS, document, value
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    OTHER_KEY,
    _approved_revision,
    _decide,
    _ingest,
    _profile,
    _propose,
    _staged,
    metric_rule,
    other_workspace,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
from tests.upload_fixtures import (
    profiling as profiling,
)

pytestmark = pytest.mark.integration

LAYOUT = document(["Time (h)", "OD 600", "pH"], [HOURS, value(), value()])
EXAMPLE = b"Time (h),OD 600,pH\n0,0.10,7.00\n1,0.20,7.05\n2,0.40,7.10\n"
LATER = b"Time (h),OD 600,pH\n0,0.12,6.90\n1,0.25,6.95\n2,0.51,7.02\n3,0.98,7.04\n"
RENAMED = b"Time (h),OD 600,pH probe\n0,0.12,6.90\n1,0.25,6.95\n2,0.51,7.02\n"


def _inspect(client, headers, staged_id) -> dict:
    response = client.get(f"/api/source-files/{staged_id}/inspection", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _matched(inspection: dict) -> list[tuple]:
    return [
        (row["kind"], row["profile"]["name"], row["profile"]["revision"]["revision_number"])
        for row in inspection["matches"]
    ]


def _upload(client, headers, staged_id, revision_id):
    form = {
        "timezone": "UTC",
        "staged_file_id": staged_id,
        "source_profile_revision_id": revision_id,
    }
    return client.post(
        "/api/upload",
        files={name: (None, value) for name, value in form.items()},
        headers=keyed(headers),
    )


def _fingerprints(revision_id: str, job_id: str) -> tuple[str | None, str | None]:
    with Session(engine) as db:
        source = db.get(DataSource, db.get_one(IngestionJob, UUID(job_id)).data_source_id)
        revision = db.scalar(
            select(SourceProfileRevision.layout_fingerprint).where(
                SourceProfileRevision.id == UUID(revision_id)
            )
        )
        return revision, source.layout_fingerprint


def test_a_later_file_of_a_reviewed_layout_matches_exactly_and_ingests_under_it(profiling, client):
    headers = profiling.session()
    profile_id, revision_id = _approved_revision(
        client, headers, _staged(client, headers, "reader.csv", EXAMPLE), LAYOUT
    )
    later = _staged(client, headers, "reader.csv", LATER)

    inspection = _inspect(client, headers, later)
    upload = _upload(client, headers, later, revision_id)
    assert upload.status_code == 202, upload.text
    _ingest()

    assert inspection["matches"] == [
        {
            "kind": "exact",
            "profile": {
                "id": profile_id,
                "name": "Plate reader",
                "revision": {"id": revision_id, "revision_number": 1},
            },
            "sheet": None,
            "known": ["Time (h)", "OD 600", "pH"],
            "new": [],
            "absent": [],
            "next_revision": None,
        }
    ]
    assert inspection["matches_limited"] is False
    assert upload.json()["source_profile"] == inspection["matches"][0]["profile"]
    revision_fingerprint, source_fingerprint = _fingerprints(revision_id, upload.json()["job_id"])
    assert revision_fingerprint is not None
    assert inspection["layout_fingerprint"] == revision_fingerprint == source_fingerprint


def test_two_profiles_that_read_a_file_exactly_are_both_listed_for_a_person_to_choose(
    profiling, client
):
    headers = profiling.session()
    example = _staged(client, headers, "reader.csv", EXAMPLE)
    _approved_revision(client, headers, example, LAYOUT, name="Reader B")
    _approved_revision(client, headers, example, LAYOUT, name="Reader A")

    inspection = _inspect(client, headers, _staged(client, headers, "reader.csv", LATER))

    assert _matched(inspection) == [("exact", "Reader A", 1), ("exact", "Reader B", 1)]


def test_a_renamed_header_is_a_partial_match_whose_body_proposes_the_next_revision(
    profiling, client
):
    headers = profiling.session()
    profile_id, _ = _approved_revision(
        client,
        headers,
        _staged(client, headers, "reader.csv", EXAMPLE),
        LAYOUT,
        sample_order="reading_after_sample",
    )
    renamed = _staged(client, headers, "reader.csv", RENAMED)

    match = _inspect(client, headers, renamed)["matches"][0]
    etag = client.get(f"/api/source-profiles/{profile_id}", headers=headers).headers["ETag"]
    proposed = client.post(
        f"/api/source-profiles/{profile_id}/revisions",
        json=match["next_revision"],
        headers=keyed({**headers, "If-Match": etag}),
    )
    assert proposed.status_code == 201, proposed.text
    revision = _profile(client, headers, profile_id)["revisions"][0]
    approved = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=revision["preview_digest"],
        source_file_id=renamed,
    )
    assert approved.status_code == 200, approved.text

    assert (match["kind"], match["known"], match["new"], match["absent"]) == (
        "partial",
        ["Time (h)", "OD 600"],
        ["pH probe"],
        ["pH"],
    )
    assert match["next_revision"]["source_file_id"] == renamed
    assert match["next_revision"]["sample_order"] == "reading_after_sample"
    assert match["next_revision"]["layout"]["header"]["find"] == ["Time (h)", "OD 600", "pH probe"]
    assert _matched(_inspect(client, headers, renamed)) == [("exact", "Plate reader", 2)]


def test_a_file_of_no_reviewed_layout_matches_nothing_and_keeps_its_drafts_fingerprint(
    profiling, client
):
    headers = profiling.session()
    _approved_revision(client, headers, _staged(client, headers, "reader.csv", EXAMPLE), LAYOUT)

    inspection = _inspect(
        client, headers, _staged(client, headers, "other.csv", b"Elapsed,Feed\n0,1\n1,2\n")
    )

    assert inspection["matches"] == []
    assert inspection["layout_fingerprint"].startswith("layout-v1:")


def test_more_reviewed_layouts_than_the_bound_are_flagged_and_the_newest_compared(
    profiling, client, monkeypatch
):
    headers = profiling.session()
    example = _staged(client, headers, "reader.csv", EXAMPLE)
    _approved_revision(client, headers, example, LAYOUT, name="Older")
    _approved_revision(client, headers, example, LAYOUT, name="Newer")
    monkeypatch.setattr(profile_matching, "MATCHED_REVISIONS", 1)

    inspection = _inspect(client, headers, _staged(client, headers, "reader.csv", LATER))

    assert _matched(inspection) == [("exact", "Newer", 1)]
    assert inspection["matches_limited"] is True


def test_a_matched_file_is_still_refused_at_a_cell_its_revision_cannot_read(profiling, client):
    headers = profiling.session()
    _, revision_id = _approved_revision(
        client, headers, _staged(client, headers, "reader.csv", EXAMPLE), LAYOUT
    )
    broken = _staged(client, headers, "reader.csv", LATER.replace(b"0.51", b"0.5l"))

    inspection = _inspect(client, headers, broken)
    upload = _upload(client, headers, broken, revision_id)
    assert upload.status_code == 202, upload.text
    _ingest(refusal="is not a number")
    job = client.get(f"/api/ingestions/{upload.json()['job_id']}", headers=headers).json()

    assert _matched(inspection) == [("exact", "Plate reader", 1)]
    assert (job["status"], job["error_code"]) == ("dead_letter", "value_not_numeric")
    assert job["safe_error_message"] == "Row 4, column 'OD 600': '0.5l' is not a number."


def test_only_live_approved_revisions_of_the_callers_workspace_are_compared_or_applied(
    profiling, client, monkeypatch
):
    headers = profiling.session()
    example = _staged(client, headers, "reader.csv", EXAMPLE)
    _, live = _approved_revision(client, headers, example, LAYOUT, name="Live")
    proposed = _propose(client, headers, example, LAYOUT, name="Proposed")
    assert proposed.status_code == 201, proposed.text
    retired_id, _ = _approved_revision(client, headers, example, LAYOUT, name="Retired")
    retire = client.post(f"/api/source-profiles/{retired_id}/retire", headers=keyed(headers))
    assert retire.status_code == 200, retire.text

    assert _matched(_inspect(client, headers, example)) == [("exact", "Live", 1)]

    other_workspace()
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("API_KEY_HASH", sha256_hex(OTHER_KEY.encode()))
    stranger = {"X-Api-Key": OTHER_KEY}
    own = _staged(client, stranger, "own.csv", EXAMPLE)

    assert _inspect(client, stranger, own)["matches"] == []
    foreign = _upload(client, stranger, own, live)
    assert (foreign.status_code, foreign.json()) == (404, {"detail": {"code": "not_found"}})


def test_a_revision_whose_channel_rules_went_stale_is_listed_and_its_upload_refused(
    profiling, client
):
    headers = profiling.session()
    example = _staged(client, headers, "reader.csv", EXAMPLE)
    _, revision = _approved_revision(
        client, headers, example, LAYOUT, channels={"OD 600": metric_rule("od_600", "AU")}
    )
    with Session(engine) as db:
        db.execute(
            update(MeasurementType)
            .where(MeasurementType.code == "od_600")
            .values(description="Changed after approval")
        )
        db.commit()

    assert [row["kind"] for row in _inspect(client, headers, example)["matches"]] == ["exact"]
    refused = _upload(client, headers, example, revision)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (
        409,
        "source_profile_rules_stale",
    )


def test_the_staged_files_a_revision_reads_exactly_are_listed_with_their_duplicates(
    profiling, client
):
    headers = profiling.session()
    example = _staged(client, headers, "reader.csv", EXAMPLE)
    _, revision_id = _approved_revision(client, headers, example, LAYOUT)
    later = _staged(client, headers, "later.csv", LATER)
    copy = _staged(client, headers, "copy.csv", LATER)
    renamed = _staged(client, headers, "renamed.csv", RENAMED)

    listed = client.get(
        "/api/source-files", params={"source_profile_revision_id": revision_id}, headers=headers
    )
    everything = client.get("/api/source-files", headers=headers)

    assert listed.status_code == 200, listed.text
    duplicates = {row["id"]: row["duplicate"] for row in listed.json()["items"]}
    assert duplicates == {example: None, later: None, copy: "staged"}
    assert len(everything.json()["items"]) == 4
    with Session(engine) as db:
        expected = db.scalar(
            select(SourceProfileRevision.layout_fingerprint).where(
                SourceProfileRevision.id == UUID(revision_id)
            )
        )
    stored = {
        staged_id: client.get(f"/api/source-files/{staged_id}", headers=headers).json()[
            "layout_fingerprint"
        ]
        for staged_id in (later, renamed)
    }
    assert expected is not None
    assert stored[later] == expected
    assert stored[renamed] not in {None, expected}


def _count(client, headers, revision_id):
    return client.get(
        "/api/source-files/count",
        params={"source_profile_revision_id": revision_id},
        headers=headers,
    )


def test_a_revision_counts_the_live_staged_files_of_its_workspace_it_reads_exactly(
    profiling, client, monkeypatch, backdate_row
):
    headers = profiling.session()
    example = _staged(client, headers, "reader.csv", EXAMPLE)
    _, revision_id = _approved_revision(client, headers, example, LAYOUT)
    later = _staged(client, headers, "later.csv", LATER)
    _staged(client, headers, "renamed.csv", RENAMED)
    expired = _staged(client, headers, "expired.csv", LATER)
    backdate_row(
        "staged_source_files", UUID(expired), timedelta(days=8), "created_at", "expires_at"
    )
    fingerprint = client.get(f"/api/source-files/{later}", headers=headers).json()[
        "layout_fingerprint"
    ]

    other_workspace()
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("API_KEY_HASH", sha256_hex(OTHER_KEY.encode()))
    stranger = {"X-Api-Key": OTHER_KEY}
    foreign = _staged(client, stranger, "reader.csv", EXAMPLE)
    foreign_fingerprint = client.get(f"/api/source-files/{foreign}", headers=stranger).json()[
        "layout_fingerprint"
    ]

    headers = profiling.session()
    counted = _count(client, headers, revision_id)
    upload = _upload(client, headers, later, revision_id)
    assert upload.status_code == 202, upload.text
    consumed = _count(client, headers, revision_id)

    assert foreign_fingerprint == fingerprint
    assert counted.status_code == 200, counted.text
    assert counted.json() == {"count": 2}
    assert consumed.json() == {"count": 1}
