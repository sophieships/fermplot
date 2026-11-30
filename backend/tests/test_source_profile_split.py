"""Splitting a staged file into runs under an approved source profile revision (#2246)."""

import json
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.db import database
from app.models.domain import DataSource
from tests.planning_fixtures import planning as planning
from tests.source_file_split_fixtures import (
    PROFILE,
    _counts,
    _drain,
    _outcome,
    _plate,
    _split,
    _staged,
)
from tests.source_file_split_fixtures import (
    splitting as splitting,
)
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import (
    OTHER_KEY,
    _approved_revision,
    _profile,
    _propose,
    other_workspace,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
from tests.upload_fixtures import (
    profiling as profiling,
)

pytestmark = pytest.mark.integration

REVIEWED = {**PROFILE, "series": {"select": "A01"}}


def test_a_split_under_an_approved_revision_reads_each_series_into_a_run_under_it(splitting):
    client, engine = splitting
    example = _staged(client, _plate(["A01", "A02"]))
    _, revision_id = _approved_revision(client, {}, example, REVIEWED)
    wells = ["A01", "A02", "A03"]
    staged_id = _staged(client, _plate(wells, hours=4))
    rows = [{"series": well, "new_run_name": f"Plate {well}"} for well in wells]

    split = _split(client, staged_id, rows, layout={"source_profile_revision_id": revision_id})

    assert split.status_code == 202, split.text
    _drain(engine, 3)
    outcome = _outcome(client, split.json()["result"]["id"])
    assert [(entry["series"], entry["status"]) for entry in outcome["series"]] == [
        (well, "completed") for well in wells
    ]
    for entry in outcome["series"]:
        listed = client.get(f"/api/runs/{entry['run']['id']}/data-sources").json()["data_sources"]
        assert [source["source_profile"]["revision"]["id"] for source in listed] == [revision_id]
    with Session(engine) as db:
        sources = db.scalars(
            select(DataSource).where(DataSource.uploaded_file_id == UUID(staged_id))
        ).all()
        assert sorted(
            (
                json.loads(source.interpretation_options)["series"]["select"],
                str(source.source_profile_revision_id),
                str(source.channel_rules_revision_id),
            )
            for source in sources
        ) == [(well, revision_id, revision_id) for well in wells]


def test_a_split_under_a_revision_it_cannot_read_is_refused_and_creates_nothing(splitting):
    client, engine = splitting
    example = _staged(client, _plate(["A01", "A02"]))
    _, approved = _approved_revision(client, {}, example, REVIEWED)
    pending = _propose(client, {}, example, REVIEWED, name="Pending")
    assert pending.status_code == 201, pending.text
    proposed = _profile(client, {}, pending.json()["result"]["id"])["revisions"][0]["id"]
    plate = _staged(client, _plate(["A01", "A02"], hours=4))
    other_layout = _staged(client, b"Time (h),Well,pH\n0,A01,7.0\n0,A02,7.1\n")
    rows = [{"series": "A01", "new_run_name": "Plate A01"}]
    before = _counts(engine)

    refused = [
        _split(client, other_layout, rows, layout={"source_profile_revision_id": approved}),
        _split(client, plate, rows, layout={"source_profile_revision_id": proposed}),
        _split(
            client,
            plate,
            rows,
            layout={"layout_profile": PROFILE, "source_profile_revision_id": approved},
        ),
        _split(client, plate, rows, layout={}),
    ]

    assert [(response.status_code, response.json()["detail"]) for response in refused] == [
        (422, {"code": "layout_not_matched"}),
        (409, {"code": "source_profile_revision_not_approved", "state": "proposed"}),
        (422, {"code": "upload_layout_conflict"}),
        (422, {"code": "invalid_source_file_split_request"}),
    ]
    assert _counts(engine) == before
    for staged_id in (other_layout, plate):
        assert client.get(f"/api/source-files/{staged_id}").status_code == 200


def test_a_split_under_a_revision_replays_once_its_profile_is_retired(splitting):
    client, engine = splitting
    example = _staged(client, _plate(["A01", "A02"]))
    profile_id, revision_id = _approved_revision(client, {}, example, REVIEWED)
    staged_id = _staged(client, _plate(["A01", "A02"], hours=4))
    rows = [{"series": "A01", "new_run_name": "Plate A01"}]
    layout = {"source_profile_revision_id": revision_id}
    split = _split(client, staged_id, rows, key="split-retired", layout=layout)
    retired = client.post(f"/api/source-profiles/{profile_id}/retire", headers=keyed({}))
    before = _counts(engine)

    replay = _split(client, staged_id, rows, key="split-retired", layout=layout)

    assert (split.status_code, retired.status_code) == (202, 200), split.text
    assert (replay.status_code, replay.headers.get("Command-Replayed")) == (202, "true")
    assert replay.json()["result"]["id"] == split.json()["result"]["id"]
    assert _counts(engine) == before


def test_a_split_naming_another_workspaces_revision_is_not_found(profiling, client, monkeypatch):
    owner = profiling.session()
    example = _staged(client, _plate(["A01", "A02"]), owner)
    _, revision_id = _approved_revision(client, owner, example, REVIEWED)
    other_workspace()
    monkeypatch.setenv("AUTH_MODE", "api_key")
    monkeypatch.setenv("API_KEY_HASH", sha256_hex(OTHER_KEY.encode()))
    stranger = {"X-Api-Key": OTHER_KEY}
    own = _staged(client, _plate(["A01", "A02"], hours=4), stranger)
    rows = [{"series": "A01", "new_run_name": "Stranger A01"}]
    before = _counts(database.engine)

    hidden = _split(
        client, own, rows, layout={"source_profile_revision_id": revision_id}, headers=stranger
    )

    assert (hidden.status_code, hidden.json()) == (404, {"detail": {"code": "not_found"}})
    assert _counts(database.engine) == before
    assert _split(client, own, rows, headers=stranger).status_code == 202
