"""A staged file matched to the workspace's reviewed layouts, and an upload under the match (#2041)."""

from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import (
    DataSource,
    IngestionJob,
    MeasurementChannel,
    SourceProfileRevision,
)
from app.services import profile_matching
from tests.layout_profile_fixtures import HOURS, document, labelled, value
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    _approved_revision,
    _decide,
    _ingest,
    _plain_upload,
    _previewed,
    _profile,
    _propose,
    _staged,
    other_session,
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
        source = db.get_one(DataSource, db.get_one(IngestionJob, UUID(job_id)).data_source_id)
        revision = db.scalar(
            select(SourceProfileRevision.layout_fingerprint).where(
                SourceProfileRevision.id == UUID(revision_id)
            )
        )
        return revision, source.layout_fingerprint


def test_inspection_and_concurrent_name_conflicts_suggest_a_free_name(profiling, client):
    headers = profiling.session()
    example = _staged(client, headers, "reader.csv", EXAMPLE)
    for name in ["reader", "reader 2"]:
        assert _propose(client, headers, example, LAYOUT, name=name).status_code == 201
    later = _staged(client, headers, "reader.csv", LATER)
    assert _inspect(client, headers, later)["suggested_profile_name"] == "reader 3"
    conflict = _propose(client, headers, later, LAYOUT, name="reader")
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["suggested_name"] == "reader 3"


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


def test_swapped_loggers_require_column_review_before_profile_reuse(profiling, client):
    headers = profiling.session()
    layout = document(
        ["Time (h)", "pH"] * 2,
        [HOURS, labelled("A"), HOURS, labelled("B", 2)],
        series="A",
    )
    header = b"Time (h),pH,Time (h),pH\n"
    example = b"Logger ID,A,Logger ID,B\n" + header + b"0,6.1,0,7.1\n"
    swapped = b"Logger ID,B,Logger ID,A\n" + header + b"1,7.2,1,6.2\n"
    first = _staged(client, headers, "first.csv", example)
    profile, revision = _approved_revision(client, headers, first, layout)
    later = _staged(client, headers, "later.csv", swapped)

    inspection = _inspect(client, headers, later)
    assert _matched(inspection) == [("series_review", "Plate reader", 1)]
    refused = _upload(client, headers, later, revision)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (
        409,
        "source_profile_series_review_required",
    )
    evidence = _previewed(client, headers, later, layout, "UTC")["accounting"]
    assert evidence["preamble_sample"] == [
        {"row": 1, "column": 0, "text": "Logger ID"},
        {"row": 1, "column": 1, "text": "B"},
        {"row": 1, "column": 2, "text": "Logger ID"},
        {"row": 1, "column": 3, "text": "A"},
    ]
    assert evidence["selected_sample"] == [
        {"row": 3, "column": 0, "text": "1"},
        {"row": 3, "column": 1, "text": "7.2"},
    ]

    reviewed = inspection["matches"][0]["next_revision"]["layout"]
    reviewed["columns"][1]["series"] = "B"
    reviewed["columns"][3]["series"] = "A"
    _, new_revision = _approved_revision(client, headers, later, reviewed, profile_id=profile)
    assert _matched(_inspect(client, headers, later)) == [("exact", "Plate reader", 2)]
    upload = _upload(client, headers, later, new_revision)
    assert upload.status_code == 202, upload.text
    _ingest()
    copy = _plain_upload(
        client, headers=keyed(headers), content=example, source_profile_revision_id=revision
    )
    assert copy.status_code == 202, copy.text
    with Session(engine) as db:
        channels = db.scalars(
            select(MeasurementChannel).where(
                MeasurementChannel.ingestion_job_id == UUID(upload.json()["job_id"])
            )
        ).all()
        assert [val for channel in channels for val in channel.value] == [6.2]

    unread = {"role": "unread", "reason": "other"}
    unlabelled = document(["Time (h)", "pH"] * 2, [HOURS, value(), HOURS, unread])
    _, unlabelled_revision = _approved_revision(
        client, headers, first, unlabelled, name="Repeated headers without a series"
    )
    refused = _plain_upload(
        client,
        headers=keyed(headers),
        content=swapped,
        source_profile_revision_id=unlabelled_revision,
    )
    assert (refused.status_code, refused.json()["detail"]["code"]) == (
        409,
        "source_profile_series_review_required",
    )


def test_two_profiles_that_read_a_file_exactly_are_both_listed_until_the_bound_is_reached(
    profiling, client, monkeypatch
):
    headers = profiling.session()
    example = _staged(client, headers, "reader.csv", EXAMPLE)
    _approved_revision(client, headers, example, LAYOUT, name="Reader B")
    _approved_revision(client, headers, example, LAYOUT, name="Reader A")

    later = _staged(client, headers, "reader.csv", LATER)
    inspection = _inspect(client, headers, later)
    monkeypatch.setattr(profile_matching, "MATCHED_REVISIONS", 1)
    limited = _inspect(client, headers, later)

    assert _matched(inspection) == [("exact", "Reader A", 1), ("exact", "Reader B", 1)]
    assert _matched(limited) == [("exact", "Reader A", 1)]
    assert limited["matches_limited"] is True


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
    stranger = other_session()
    own = _staged(client, stranger, "own.csv", EXAMPLE)

    assert _inspect(client, stranger, own)["matches"] == []
    foreign = _upload(client, stranger, own, live)
    assert (foreign.status_code, foreign.json()) == (404, {"detail": {"code": "not_found"}})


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
    copy = _staged(client, headers, "copy.csv", LATER)
    expired = _staged(client, headers, "expired.csv", LATER)
    backdate_row(
        "staged_source_files", UUID(expired), timedelta(days=8), "created_at", "expires_at"
    )
    fingerprint = client.get(f"/api/source-files/{later}", headers=headers).json()[
        "layout_fingerprint"
    ]

    other_workspace()
    stranger = other_session()
    foreign = _staged(client, stranger, "reader.csv", EXAMPLE)
    foreign_fingerprint = client.get(f"/api/source-files/{foreign}", headers=stranger).json()[
        "layout_fingerprint"
    ]

    headers = profiling.session()
    counted = _count(client, headers, revision_id)
    listed = client.get(
        "/api/source-files", params={"source_profile_revision_id": revision_id}, headers=headers
    )
    upload = _upload(client, headers, later, revision_id)
    assert upload.status_code == 202, upload.text
    consumed = _count(client, headers, revision_id)

    assert foreign_fingerprint == fingerprint
    assert counted.status_code == 200, counted.text
    assert counted.json() == {"count": 3}
    assert listed.status_code == 200, listed.text
    assert {row["id"]: row["duplicate"] for row in listed.json()["items"]} == {
        example: None,
        later: None,
        copy: "staged",
    }
    assert consumed.json() == {"count": 2}
