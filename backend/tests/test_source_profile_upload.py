"""An upload read under an approved source profile revision instead of an inline layout (#2040)."""

import json
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.layout_profile.grammar import canonical_json, parse_profile
from app.db.database import engine
from app.models.domain import (
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    Unit,
)
from tests.channel_rules_fixtures import (
    CSV,
    LAYOUT,
    STALE,
    glucose_rules,
    rules_upload,
    source_state,
)
from tests.layout_profile_fixtures import HOURS, document, value
from tests.unit_resolution_support import create_run, keyed
from tests.upload_fixtures import (
    PLAIN_CSV,
    PROFILE_LAYOUT,
    _approved_revision,
    _decide,
    _ingest,
    _previewed,
    _profile,
    _promote,
    _propose,
    _receipts,
    _row_counts,
    _staged,
    metric_rule,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
from tests.upload_fixtures import (
    profiling as profiling,
)
from tests.workbook_fixtures import one_sheet

pytestmark = pytest.mark.integration


def _upload(client, headers, *, key=None, content=PLAIN_CSV, **form):
    return client.post(
        "/api/upload",
        data={"timezone": "UTC", **form},
        files={"file": ("reader.csv", content, "text/csv")},
        headers=keyed(headers, key),
    )


def _profile_etag(client, headers, profile_id) -> str:
    return client.get(f"/api/source-profiles/{profile_id}", headers=headers).headers["ETag"]


def _ingested(job_id: str) -> tuple[dict, UUID | None]:
    with Session(engine) as db:
        job = db.get_one(IngestionJob, UUID(job_id))
        source = db.get_one(DataSource, job.data_source_id)
        channels = db.scalars(
            select(MeasurementChannel).where(MeasurementChannel.ingestion_job_id == job.id)
        ).all()
        records = sorted(
            (ch.row_index[i], ch.column_name, ch.value[i], ch.unit_symbol)
            for ch in channels
            for i in range(ch.point_count)
        )
        return {
            "job": (job.status, job.error_message),
            "interpretation": (
                source.source_kind,
                source.parser_version,
                source.interpretation_options,
                source.interpretation_fingerprint,
            ),
            "records": records,
        }, source.source_profile_revision_id


def test_an_upload_under_an_approved_revision_ingests_as_its_inline_layout_and_names_it(
    profiling, client
):
    headers = profiling.session()
    _, revision_id = _approved_revision(
        client, headers, _staged(client, headers, "reader.csv", PLAIN_CSV)
    )
    inline = _upload(
        client, headers, layout_profile=canonical_json(parse_profile(json.dumps(PROFILE_LAYOUT)))
    )
    profiled = _upload(client, headers, source_profile_revision_id=revision_id)
    assert inline.status_code == 202, inline.text
    assert profiled.status_code == 202, profiled.text
    _ingest()
    _ingest()

    inline_read, inline_revision = _ingested(inline.json()["job_id"])
    profiled_read, profiled_revision = _ingested(profiled.json()["job_id"])
    assert profiled_read == inline_read
    assert profiled_read["job"] == ("completed", None)
    assert len(profiled_read["records"]) == 2
    assert (inline_revision, profiled_revision) == (None, UUID(revision_id))
    assert inline.json()["source_profile"] is None
    assert profiled.json()["source_profile"]["revision"]["id"] == revision_id


@pytest.mark.parametrize("unit", ["min", ""])
def test_an_explicit_revision_supplies_only_a_missing_elapsed_unit(profiling, client, unit):
    headers = profiling.session()
    layout = document(["Elapsed", "pH"], [HOURS, value()], units="row_below_header")
    example = b"Elapsed,pH\nh,pH\n0,7\n1,6\n"
    _, revision = _approved_revision(
        client, headers, _staged(client, headers, "first.csv", example), layout
    )
    content = f"Elapsed,pH\n{unit},pH\n0,7\n0.5,6\n".encode()
    staged = _staged(client, headers, "second.csv", content)
    preview = _previewed(client, headers, staged, layout, "UTC")
    upload = _upload(client, headers, content=content, source_profile_revision_id=revision)
    assert upload.status_code == 202, upload.text
    job_id = upload.json()["job_id"]
    _ingest(refusal="elapsed time unit" if unit else None)
    stored = source_state(job_id)
    if unit:
        refusal = preview["refusal"]
        assert refusal["code"] == "layout_unit_conflict"
        assert refusal["message"] == (
            "Row 2, column 'Elapsed' uses minutes. The source profile uses hours. "
            "Approve a new source profile revision before uploading this file."
        )
        assert stored["job"][:2] == ("dead_letter", "layout_unit_conflict")
        assert not stored["channels"]
    else:
        assert preview["refusal"] is None
        assert stored["job"][0] == "completed"
        with Session(engine) as db:
            (channel,) = db.scalars(
                select(MeasurementChannel).where(
                    MeasurementChannel.ingestion_job_id == UUID(job_id)
                )
            ).all()
            assert channel.time_hours == [0, 0.5]


@pytest.mark.parametrize(("old_name", "name"), [("Elapsed", "Elapsed"), ("Time (h)", "Time (min)")])
def test_a_changed_clock_can_be_reviewed_and_approved_on_the_original_profile(
    profiling, client, old_name, name
):
    headers = profiling.session()
    layout = document([old_name, "pH"], [HOURS, value()], units="row_below_header")
    first = f"{old_name},pH\nh,pH\n0,7\n1,6\n2,5\n".encode()
    example = _staged(client, headers, "first.csv", first)
    profile_id, old = _approved_revision(client, headers, example, layout)
    content = f"{name},pH\nmin,pH\n0,7\n30,6\n60,5\n".encode()
    staged = _staged(client, headers, "later.csv", content)
    inspection = client.get(f"/api/source-files/{staged}/inspection", headers=headers)
    (match,) = inspection.json()["matches"]
    assert match["kind"] == "partial"
    assert match["time_unit_changes"] == [
        f"Table column 1 ({name}) uses minutes. The approved profile uses hours."
    ]
    draft = match["next_revision"]
    same, approved = _approved_revision(
        client, headers, staged, draft["layout"], channels=draft["channels"], profile_id=profile_id
    )
    assert same == profile_id and approved != old
    upload = _upload(client, headers, content=content, source_profile_revision_id=approved)
    assert upload.status_code == 202, upload.text
    _ingest()
    with Session(engine) as db:
        (channel,) = db.scalars(
            select(MeasurementChannel).where(
                MeasurementChannel.ingestion_job_id == UUID(upload.json()["job_id"])
            )
        ).all()
        assert channel.time_hours == [0, 0.5, 1]


@pytest.mark.parametrize("path", ["multipart", "promotion"])
@pytest.mark.parametrize("pinned", [False, True], ids=["no_rule", "pinned_unit"])
def test_a_workbook_upload_under_a_revision_with_other_units(profiling, client, path, pinned):
    headers = profiling.session()
    layout = document(["Time (h)", "Glucose"], [HOURS, value()], units="row_below_header")
    layout["container"] = {"kind": "workbook", "sheet": "Data", "header_rows": 1}
    example = one_sheet([["Time (h)", "Glucose"], ["h", "mg/L"], [0, 1000], [1, 2000]], "Data")
    incoming = one_sheet([["Time (h)", "Glucose"], ["h", "g/L"], [0, 1], [1, 2]], "Data")
    channels = {"Glucose": metric_rule("glucose", "mg/L")} if pinned else {}
    _, revision_id = _approved_revision(
        client,
        headers,
        _staged(client, headers, "example.xlsx", example),
        layout,
        channels=channels,
    )

    if path == "multipart":
        uploaded = rules_upload(client, headers, revision_id, incoming, filename="incoming.xlsx")
    else:
        staged = _staged(client, headers, "incoming.xlsx", incoming)
        uploaded = _promote(
            client,
            headers,
            staged,
            create_run("Incoming workbook"),
            source_profile_revision_id=revision_id,
        )

    assert uploaded.status_code == 202, uploaded.text
    job_id = uploaded.json()["job_id"]
    _ingest(refusal="the unit its channel rule declares" if pinned else None)
    stored = source_state(job_id)
    with Session(engine) as db:
        source = db.get_one(DataSource, stored["source_id"])
        channels = db.execute(
            select(MeasurementChannel.unit_symbol, Unit.symbol)
            .outerjoin(Unit, Unit.id == MeasurementChannel.source_unit_id)
            .where(MeasurementChannel.data_source_id == source.id)
        ).all()
    assert source.source_profile_revision_id == UUID(revision_id)
    if pinned:
        assert stored["job"][:2] == ("dead_letter", "layout_unit_conflict")
        assert not stored["channels"]
        assert channels == []
    else:
        assert stored["job"][0] == "completed"
        assert stored["channels"] == {"Glucose": 2}
        assert channels == [("g/L", "g/L")]


def test_the_profile_counts_and_the_run_names_the_sources_uploaded_under_a_revision(
    profiling, client
):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", PLAIN_CSV)
    profile_id, first = _approved_revision(client, headers, staged_id)
    _, second = _approved_revision(client, headers, staged_id, profile_id=profile_id)
    inline = _upload(
        client, headers, layout_profile=canonical_json(parse_profile(json.dumps(PROFILE_LAYOUT)))
    )
    profiled = {first: 1, second: 2}
    uploads = {
        revision_id: _upload(client, headers, source_profile_revision_id=revision_id)
        for revision_id in profiled
    }
    third = _propose(
        client,
        {**headers, "If-Match": _profile_etag(client, headers, profile_id)},
        staged_id,
        profile_id=profile_id,
    )
    assert third.status_code == 201, third.text

    counts = [
        revision["source_count"] for revision in _profile(client, headers, profile_id)["revisions"]
    ]
    assert counts == [0, 1, 1]
    named = {}
    for upload in (inline, *uploads.values()):
        listed = client.get(f"/api/runs/{upload.json()['run_id']}/data-sources", headers=headers)
        assert listed.status_code == 200, listed.text
        for source in listed.json()["data_sources"]:
            named[source["id"]] = source["source_profile"]
    assert named[inline.json()["data_source_id"]] is None
    for revision_id, number in profiled.items():
        assert named[uploads[revision_id].json()["data_source_id"]] == {
            "id": profile_id,
            "name": "Plate reader",
            "revision": {"id": revision_id, "revision_number": number},
        }


def test_an_upload_refuses_a_revision_it_cannot_read_under(profiling, client):
    headers = profiling.session()
    example = _staged(client, headers, "reader.csv", PLAIN_CSV)
    retired_profile, retired = _approved_revision(client, headers, example)
    assert (
        client.post(
            f"/api/source-profiles/{retired_profile}/retire", headers=keyed(headers)
        ).status_code
        == 200
    )
    proposed_profile = _propose(client, headers, example, name="Pending").json()["result"]["id"]
    proposed = _profile(client, headers, proposed_profile)["revisions"][0]["id"]
    rejected_profile = _propose(client, headers, example, name="Refused").json()["result"]["id"]
    rejected = _profile(client, headers, rejected_profile)["revisions"][0]["id"]
    assert _decide(client, headers, rejected_profile, rejected, "reject").status_code == 200
    before = _row_counts(engine)

    refusals = [
        _upload(
            client,
            headers,
            source_profile_revision_id=proposed,
            layout_profile=json.dumps(PROFILE_LAYOUT),
        ),
        _upload(client, headers, source_profile_revision_id=proposed),
        _upload(client, headers, source_profile_revision_id=rejected),
        _upload(client, headers, source_profile_revision_id=retired),
        _upload(client, headers, source_profile_revision_id=str(uuid4())),
    ]
    assert [(row.status_code, row.json()["detail"]) for row in refusals] == [
        (422, {"code": "upload_layout_conflict"}),
        (409, {"code": "source_profile_revision_not_approved", "state": "proposed"}),
        (409, {"code": "source_profile_revision_not_approved", "state": "rejected"}),
        (409, {"code": "source_profile_retired"}),
        (404, {"code": "not_found"}),
    ]
    assert _row_counts(engine) == before


def _retire(client, headers, profile_id) -> None:
    retired = client.post(f"/api/source-profiles/{profile_id}/retire", headers=keyed(headers))
    assert retired.status_code == 200, retired.text


def _restate_glucose(*_) -> None:
    with Session(engine) as db:
        db.execute(
            update(MeasurementType)
            .where(MeasurementType.code == "glucose")
            .values(description="Glucose as the analyser reports it")
        )
        db.commit()


@pytest.mark.parametrize(
    ("unreadable", "code"),
    [(_retire, "source_profile_retired"), (_restate_glucose, STALE)],
    ids=["retired", "stale"],
)
def test_a_retry_under_a_revision_since_made_unreadable_replays_and_a_new_key_is_refused(
    profiling, client, unreadable, code
):
    headers = profiling.session()
    profile_id, revision_id = _approved_revision(
        client,
        headers,
        _staged(client, headers, "reader.csv", CSV),
        LAYOUT,
        channels=glucose_rules(),
    )
    first = _upload(
        client, headers, key="retried-upload", content=CSV, source_profile_revision_id=revision_id
    )
    unreadable(client, headers, profile_id)
    before = (_row_counts(engine), _receipts(engine))

    retry = _upload(
        client, headers, key="retried-upload", content=CSV, source_profile_revision_id=revision_id
    )
    fresh = _upload(client, headers, content=CSV, source_profile_revision_id=revision_id)

    assert first.status_code == 202, first.text
    assert (retry.status_code, retry.headers.get("Command-Replayed")) == (202, "true"), retry.text
    assert retry.headers["Command-Receipt-ID"] == first.headers["Command-Receipt-ID"]
    assert retry.json()["job_id"] == first.json()["job_id"]
    assert (fresh.status_code, fresh.json()["detail"]["code"]) == (409, code)
    assert (_row_counts(engine), _receipts(engine)) == before
