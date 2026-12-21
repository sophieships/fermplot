"""Source profiles: proposing on an example, digest-bound approval, revisions, retirement (#2040)."""

import json
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.digests import sha256_hex
from app.core.layout_profile.grammar import canonical_json, parse_profile
from app.db.database import engine
from app.kernel.refusals import Refusal
from app.kernel.wire import REPLAYED_HEADER
from app.models.domain import AuditLog, Species
from app.services.source_profiles import require_session_credential
from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, document, value
from tests.unit_resolution_support import INGEST_WORKSPACE_ID, keyed
from tests.upload_fixtures import (
    PLAIN_CSV,
    PROFILE_LAYOUT,
    PROFILE_VIEWER,
    _approved_revision,
    _decide,
    _previewed,
    _profile,
    _propose,
    _staged,
    catalogue_admin,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
from tests.upload_fixtures import (
    profiling as profiling,
)

pytestmark = pytest.mark.integration


def _code(response) -> str:
    return response.json()["detail"]["code"]


def test_a_profile_is_proposed_on_its_example_approved_once_and_read_back(profiling, client):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", PLAIN_CSV)
    seen = _previewed(client, headers, staged_id, PROFILE_LAYOUT, "UTC")["preview_digest"]

    created = _propose(client, headers, staged_id)
    assert created.status_code == 201, created.text
    profile_id = created.json()["result"]["id"]
    assert created.json()["result"]["kind"] == "source_profile"
    assert created.headers["Location"] == f"/api/source-profiles/{profile_id}"
    assert created.headers["ETag"] == f'"source_profile:{profile_id}:1"'
    proposed = _profile(client, headers, profile_id)
    revision = proposed["revisions"][0]
    assert (proposed["name"], proposed["record_revision"]) == ("Plate reader", 1)
    assert proposed["latest_approved_revision_id"] is None
    assert (revision["revision_number"], revision["state"]) == (1, "proposed")
    assert revision["example_sha256"] == sha256_hex(PLAIN_CSV)
    assert (revision["example_timezone"], revision["preview_digest"]) == ("UTC", seen)

    approved = _decide(
        client, headers, profile_id, revision["id"], preview_digest=seen, source_file_id=staged_id
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["result"] == {
        "kind": "source_profile_revision",
        "id": revision["id"],
        "record_revision": "2",
    }
    assert approved.headers["ETag"] == f'"source_profile:{profile_id}:2"'
    decided = _profile(client, headers, profile_id)
    assert decided["latest_approved_revision_id"] == revision["id"]
    assert decided["revisions"][0]["state"] == "approved"
    assert decided["revisions"][0]["approved_preview_digest"] == seen
    assert decided["revisions"][0]["decided_by"] is not None
    with Session(engine) as db:
        audited = db.scalars(
            select(AuditLog)
            .where(AuditLog.target_type == "source_profile", AuditLog.target_id == profile_id)
            .order_by(AuditLog.id)
        ).all()
    assert [(row.action, row.workspace_id) for row in audited] == [
        ("create", INGEST_WORKSPACE_ID),
        ("review", INGEST_WORKSPACE_ID),
    ]
    assert audited[0].after_json == {
        "name": "Plate reader",
        "revision_id": revision["id"],
        "revision_number": 1,
        "state": "proposed",
        "example_sha256": sha256_hex(PLAIN_CSV),
        "preview_digest": seen,
    }

    for verdict, body in (
        ("approve", {"preview_digest": seen, "source_file_id": staged_id}),
        ("reject", {}),
    ):
        again = _decide(client, headers, profile_id, revision["id"], verdict, **body)
        assert again.status_code == 409, again.text
        assert again.json()["detail"] == {
            "code": "source_profile_revision_decided",
            "state": "approved",
        }
    read = client.get(
        f"/api/source-profiles/{profile_id}/revisions/{revision['id']}", headers=headers
    )
    assert read.status_code == 200, read.text
    assert read.json()["layout"] == json.loads(
        canonical_json(parse_profile(json.dumps(PROFILE_LAYOUT)))
    )
    listed = client.get("/api/source-profiles", headers=headers).json()
    assert [(row["id"], row["latest_approved_revision_id"]) for row in listed["items"]] == [
        (profile_id, revision["id"])
    ]
    taken = _propose(client, headers, staged_id)
    assert (taken.status_code, _code(taken)) == (409, "source_profile_name_taken")


def test_an_approval_is_refused_once_a_bound_metric_changes_until_its_new_preview_is_seen(
    profiling, client
):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", PLAIN_CSV)
    profile_id = _propose(client, headers, staged_id).json()["result"]["id"]
    revision = _profile(client, headers, profile_id)["revisions"][0]

    admin = dict(profiling.admin)
    catalogue_admin(admin)
    edited = client.put("/api/metrics/od_600", json={"display_name": "Turbidity"}, headers=admin)
    assert edited.status_code == 200, edited.text

    headers = profiling.session()
    stale = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=revision["preview_digest"],
        source_file_id=staged_id,
    )
    assert (stale.status_code, _code(stale)) == (409, "preview_digest_mismatch")
    current = _previewed(client, headers, staged_id, PROFILE_LAYOUT, "UTC")["preview_digest"]
    assert current != revision["preview_digest"]
    approved = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=current,
        source_file_id=staged_id,
    )
    assert approved.status_code == 200, approved.text
    stored = _profile(client, headers, profile_id)["revisions"][0]
    assert (stored["preview_digest"], stored["approved_preview_digest"]) == (
        revision["preview_digest"],
        current,
    )


def test_approval_needs_a_new_preview_after_a_bound_species_formula_changes(profiling, client):
    headers = profiling.session()
    column = "Acetate (g/L)"
    layout = document(["Time (h)", column], [HOURS, value()])
    staged_id = _staged(client, headers, "acetate.csv", b"Time (h),Acetate (g/L)\n0,1\n1,2\n")
    preview = _previewed(client, headers, staged_id, layout, "UTC")
    assert preview["series"][0]["binding"]["metric"]["code"] == "acetate_conc"
    created = _propose(client, headers, staged_id, layout)
    assert created.status_code == 201, created.text
    profile_id = created.json()["result"]["id"]
    revision = _profile(client, headers, profile_id)["revisions"][0]

    with Session(engine) as db:
        db.get_one(Species, "nitrogen").name = "Elemental nitrogen"
        db.commit()
    assert (
        _previewed(client, headers, staged_id, layout, "UTC")["preview_digest"]
        == (preview["preview_digest"])
    )
    with Session(engine) as db:
        acetate = db.get_one(Species, "acetate")
        acetate.formula, acetate.charge = "C2H4O2", 0
        db.commit()

    stale = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=preview["preview_digest"],
        source_file_id=staged_id,
    )
    assert stale.status_code == 409, stale.text
    assert _code(stale) == "preview_digest_mismatch"
    current = _previewed(client, headers, staged_id, layout, "UTC")["preview_digest"]
    approved = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=current,
        source_file_id=staged_id,
    )
    assert approved.status_code == 200, approved.text


def test_the_example_staged_again_approves_and_other_bytes_do_not(profiling, client):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", PLAIN_CSV)
    profile_id = _propose(client, headers, staged_id).json()["result"]["id"]
    revision = _profile(client, headers, profile_id)["revisions"][0]
    assert client.delete(f"/api/source-files/{staged_id}", headers=keyed(headers)).status_code in {
        200,
        204,
    }

    url = f"/api/source-profiles/{profile_id}/revisions/{revision['id']}"
    assert client.get(url, headers=headers).json()["example_source_file_id"] is None
    other = _staged(client, headers, "other.csv", PLAIN_CSV.replace(b"0.2", b"0.3"))
    refused = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=revision["preview_digest"],
        source_file_id=other,
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {
        "code": "source_profile_example_mismatch",
        "example_sha256": sha256_hex(PLAIN_CSV),
    }
    _staged(client, headers, "earlier-copy.csv", PLAIN_CSV)
    again = _staged(client, headers, "renamed.csv", PLAIN_CSV)
    assert client.get(url, headers=headers).json()["example_source_file_id"] == again
    approved = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=revision["preview_digest"],
        source_file_id=again,
    )
    assert approved.status_code == 200, approved.text


def test_a_newer_approval_leaves_an_older_proposal_open_only_for_rejection(profiling, client):
    headers = profiling.session()
    file_id = _staged(client, headers, "reader.csv", PLAIN_CSV)
    profile_id = _propose(client, headers, file_id).json()["result"]["id"]
    first = _profile(client, headers, profile_id)["revisions"][0]
    _, approved = _approved_revision(client, headers, file_id, profile_id=profile_id)

    stale = _decide(
        client,
        headers,
        profile_id,
        first["id"],
        preview_digest=first["preview_digest"],
        source_file_id=file_id,
    )
    assert (stale.status_code, _code(stale)) == (409, "source_profile_revision_superseded")
    assert _decide(client, headers, profile_id, first["id"], "reject").status_code == 200
    assert _profile(client, headers, profile_id)["latest_approved_revision_id"] == approved


def test_an_approval_without_a_key_commits_and_its_keyless_repeat_is_refused(profiling, client):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", PLAIN_CSV)
    profile_id = _propose(client, headers, staged_id).json()["result"]["id"]
    revision = _profile(client, headers, profile_id)["revisions"][0]
    url = f"/api/source-profiles/{profile_id}/revisions/{revision['id']}/approve"
    body = {"preview_digest": revision["preview_digest"], "source_file_id": staged_id}

    approved = client.post(url, json=body, headers=headers)
    again = client.post(url, json=body, headers=headers)

    assert approved.status_code == 200, approved.text
    assert REPLAYED_HEADER not in approved.headers
    assert approved.json()["result"]["id"] == revision["id"]
    assert approved.json()["idempotency_key"]
    assert (again.status_code, _code(again)) == (409, "source_profile_revision_decided")
    assert _profile(client, headers, profile_id)["revisions"][0]["state"] == "approved"


@pytest.mark.parametrize(
    "layout",
    [
        document(["Time (h)", "Absent"], [HOURS, value()]),
        document(
            ["Time (h)", "Sample", "Glucose"],
            [HOURS, SAMPLE_CODE, analyte("glucose")],
            target="samples",
        ),
    ],
    ids=["header_not_found", "samples_target"],
)
def test_a_layout_the_preview_refuses_is_proposed_but_never_approved(profiling, client, layout):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", PLAIN_CSV)
    created = _propose(client, headers, staged_id, layout)
    assert created.status_code == 201, created.text
    profile_id = created.json()["result"]["id"]
    revision = _profile(client, headers, profile_id)["revisions"][0]

    refused = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=revision["preview_digest"] or "0" * 64,
        source_file_id=staged_id,
    )
    assert (refused.status_code, _code(refused)) == (409, "source_profile_preview_refused")
    assert refused.json()["detail"]["refusal"]["code"]
    rejected = _decide(client, headers, profile_id, revision["id"], "reject")
    assert rejected.status_code == 200, rejected.text
    assert _profile(client, headers, profile_id)["revisions"][0]["state"] == "rejected"


def test_a_revision_names_the_record_revision_it_follows_and_a_retired_profile_takes_none(
    profiling, client
):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", PLAIN_CSV)
    profile_id, first = _approved_revision(client, headers, staged_id)
    revisions = f"/api/source-profiles/{profile_id}/revisions"
    body = {"source_file_id": staged_id, "timezone": "UTC", "layout": PROFILE_LAYOUT}

    missing = client.post(revisions, json=body, headers=keyed(headers))
    stale = client.post(
        revisions,
        json=body,
        headers=keyed({**headers, "If-Match": f'"source_profile:{profile_id}:1"'}),
    )
    assert (missing.status_code, stale.status_code) == (428, 412)
    etag = client.get(f"/api/source-profiles/{profile_id}", headers=headers).headers["ETag"]
    proposed = client.post(revisions, json=body, headers=keyed({**headers, "If-Match": etag}))
    assert proposed.status_code == 201, proposed.text
    second = proposed.json()["result"]["id"]
    assert proposed.headers["Location"] == f"{revisions}/{second}"
    read = _profile(client, headers, profile_id)
    assert [row["revision_number"] for row in read["revisions"]] == [2, 1]
    assert (read["record_revision"], read["latest_approved_revision_id"]) == (3, first)

    retired = client.post(f"/api/source-profiles/{profile_id}/retire", headers=keyed(headers))
    assert retired.status_code == 200, retired.text
    current = {**headers, "If-Match": retired.headers["ETag"]}
    refusals = [
        client.post(revisions, json=body, headers=keyed(current)),
        client.post(
            revisions, json={**body, "source_file_id": str(uuid4())}, headers=keyed(current)
        ),
        _decide(
            client,
            headers,
            profile_id,
            second,
            preview_digest=read["revisions"][0]["preview_digest"],
            source_file_id=staged_id,
        ),
        _decide(client, headers, profile_id, second, "reject"),
        client.post(f"/api/source-profiles/{profile_id}/retire", headers=keyed(headers)),
    ]
    assert [(row.status_code, _code(row)) for row in refusals] == [
        (409, "source_profile_retired")
    ] * 5
    assert _profile(client, headers, profile_id)["retired_at"] is not None


def test_a_retried_proposal_replays_though_the_revision_it_named_is_now_stale(profiling, client):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", PLAIN_CSV)
    profile_id, _ = _approved_revision(client, headers, staged_id)
    revisions = f"/api/source-profiles/{profile_id}/revisions"
    body = {"source_file_id": staged_id, "timezone": "UTC", "layout": PROFILE_LAYOUT}
    etag = client.get(f"/api/source-profiles/{profile_id}", headers=headers).headers["ETag"]
    sent = keyed({**headers, "If-Match": etag})

    proposed = client.post(revisions, json=body, headers=sent)
    retried = client.post(revisions, json=body, headers=sent)

    assert proposed.status_code == 201, proposed.text
    assert (retried.status_code, retried.headers.get("Command-Replayed")) == (201, "true")
    assert retried.json()["result"] == proposed.json()["result"]
    assert [
        row["revision_number"] for row in _profile(client, headers, profile_id)["revisions"]
    ] == [2, 1]


def test_a_viewer_reads_profiles_but_cannot_change_them(profiling, client):
    headers = dict(profiling.admin)
    staged_id = _staged(client, headers, "reader.csv", PLAIN_CSV)
    profile_id = _propose(client, headers, staged_id).json()["result"]["id"]
    revision = _profile(client, headers, profile_id)["revisions"][0]
    approval = {"preview_digest": revision["preview_digest"], "source_file_id": staged_id}
    viewer = profiling.session(PROFILE_VIEWER)
    assert client.get("/api/source-profiles", headers=viewer).status_code == 200
    assert client.get(f"/api/source-profiles/{profile_id}", headers=viewer).status_code == 200
    writes = [
        _propose(client, viewer, staged_id, name="Viewer's"),
        _decide(client, viewer, profile_id, revision["id"], **approval),
        _decide(client, viewer, profile_id, revision["id"], "reject"),
        client.post(f"/api/source-profiles/{profile_id}/retire", headers=keyed(viewer)),
    ]
    assert [(row.status_code, _code(row)) for row in writes] == [
        (403, "workspace_permission_denied")
    ] * 4
    assert _profile(client, viewer, profile_id)["revisions"][0]["state"] == "proposed"


def test_profile_approval_requires_a_human_session(principal_factory):
    human = principal_factory("scientist", principal_type="user", credential_type="session")
    actor = human.model_copy(update={"credential_type": "delegated"})

    with pytest.raises(Refusal) as refused:
        require_session_credential(actor)

    assert (refused.value.status, refused.value.detail) == (
        403,
        {"code": "session_credential_required"},
    )


def test_a_delegated_credential_reaches_no_source_profile_route(delegated):
    client, _ = delegated
    secret, _ = _mint(client, role_ceiling="scientist")
    headers = keyed(_bearer(secret))
    profile = "/api/source-profiles/00000000-0000-4000-8000-000000000001"
    revision = f"{profile}/revisions/00000000-0000-4000-8000-000000000002"
    for method, path in (
        ("get", "/api/source-profiles"),
        ("post", "/api/source-profiles"),
        ("get", profile),
        ("post", f"{profile}/revisions"),
        ("get", revision),
        ("post", f"{revision}/approve"),
        ("post", f"{revision}/reject"),
        ("post", f"{profile}/retire"),
    ):
        denied = getattr(client, method)(path, headers=headers)
        assert denied.status_code == 403, path
        assert denied.json()["detail"] == {"code": "delegated_route_denied"}, path
