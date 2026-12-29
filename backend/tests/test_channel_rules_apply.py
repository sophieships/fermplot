"""Applying a newer source profile revision's channel rules to a data source (#2042)."""

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api import channel_rules_commands
from app.db.database import engine
from app.models.domain import (
    AuditLog,
    DataSource,
    MetricMapping,
    Run,
    SourceProfile,
    SourceProfileRevision,
)
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND
from tests.channel_rules_fixtures import (
    GLUCOSE,
    IGNORE,
    LAYOUT,
    NOT_FOUND,
    SETPOINT,
    _counted,
    apply,
    glucose_rules,
    ingested_under_rules,
    pins,
    source_state,
    uploaded,
)
from tests.database_synchronization import wait_for_blocked_session
from tests.delegated_fixtures import _bearer, _mint
from tests.delegated_fixtures import delegated as delegated
from tests.layout_profile_fixtures import HOURS, document, value
from tests.unit_resolution_support import (
    adopt_default_units,
    channel_rows,
    keyed,
    remove_ingest_membership,
    unit_evidence,
)
from tests.upload_fixtures import (
    _approved_revision,
    _ingest,
    _plain_upload,
    _profile,
    _propose,
    _staged,
    metric_rule,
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


def test_applying_a_newer_revision_repins_the_rules_reprocesses_and_keeps_a_manual_mapping(
    profiling, client
):
    headers = profiling.session()
    staged_id, profile_id, first, source_id = ingested_under_rules(client, headers)
    with Session(engine) as db:
        glucose = db.scalar(
            select(MetricMapping.id).where(
                MetricMapping.data_source_id == source_id, MetricMapping.column_name == GLUCOSE
            )
        )
    edited = client.patch(
        f"/api/metric-mappings/{glucose}",
        json={"unit_id": metric_rule("glucose", "g/L")["unit_id"]},
        headers=keyed(headers),
    )
    assert edited.status_code == 200, edited.text
    newer = {
        GLUCOSE: {"action": "ignore", "reason": "not_wanted"},
        SETPOINT: metric_rule("temperature", "C"),
    }
    _, second = _approved_revision(
        client, headers, staged_id, LAYOUT, profile_id=profile_id, channels=newer
    )

    applied = apply(client, headers, source_id, second)
    assert applied.status_code == 202, applied.text
    _ingest()

    source = source_state(applied.json()["id"])
    assert source["job"] == ("completed", None, None)
    assert pins(source_id) == (first, second, 2)
    assert source["mappings"] == {
        GLUCOSE: ("manual", "glucose", "g/L", False, None),
        SETPOINT: ("profile", "temperature", "C", False, None),
    }
    assert source["channels"] == Counter({GLUCOSE: 2, SETPOINT: 2})
    assert source["evidence"] == {("manual", None), ("profile", second)}
    with Session(engine) as db:
        audited = db.scalars(
            select(AuditLog).where(
                AuditLog.target_type == "data_source", AuditLog.target_id == str(source_id)
            )
        ).all()
    assert [(row.action, row.before_json, row.after_json) for row in audited] == [
        (
            "update",
            {"channel_rules_revision_id": first},
            {"channel_rules_revision_id": second},
        )
    ]


def test_channel_rules_reprocess_refuses_a_revoked_initiator(profiling, client):
    headers = profiling.session()
    staged_id, profile_id, first, source_id = ingested_under_rules(client, headers)
    newer = {GLUCOSE: metric_rule("lactate_conc", "mg/L"), SETPOINT: IGNORE}
    _, second = _approved_revision(
        client, headers, staged_id, LAYOUT, profile_id=profile_id, channels=newer
    )
    applied = apply(client, headers, source_id, second)
    assert applied.status_code == 202, applied.text
    job_id = applied.json()["id"]
    before = source_state(job_id)
    run_id = before["run_id"]
    original_channels = [ch.id for ch in channel_rows(run_id, GLUCOSE)]
    with Session(engine) as db:
        original_revision = db.get_one(Run, UUID(run_id)).data_revision
    remove_ingest_membership(headers["Authorization"])

    _ingest(refusal="no longer has the required access")

    after = source_state(job_id)
    assert after["job"][:2] == ("dead_letter", "authority_revoked")
    assert {key: after[key] for key in ("mappings", "channels", "evidence")} == {
        key: before[key] for key in ("mappings", "channels", "evidence")
    }
    assert [ch.id for ch in channel_rows(run_id, GLUCOSE)] == original_channels
    assert pins(source_id) == (first, second, 2)
    with Session(engine) as db:
        assert db.get_one(Run, UUID(run_id)).data_revision == original_revision


def _mappings(client, headers, source_id) -> dict[str, dict]:
    response = client.get(f"/api/data-sources/{source_id}/metric-mappings", headers=headers)
    assert response.status_code == 200, response.text
    return {row["original_column"]: row for row in response.json()["mappings"]}


def test_a_profile_mapping_names_the_pinned_revision_while_that_revisions_rule_binds_it(
    profiling, client
):
    headers = profiling.session()
    staged_id, profile_id, first, source_id = ingested_under_rules(client, headers)
    newer = {GLUCOSE: metric_rule("lactate_conc", "mg/L"), SETPOINT: IGNORE}
    _, second = _approved_revision(
        client, headers, staged_id, LAYOUT, profile_id=profile_id, channels=newer
    )
    revision = {
        number: {
            "id": profile_id,
            "name": "Plate reader",
            "revision": {"id": revision_id, "revision_number": number},
        }
        for number, revision_id in ((1, first), (2, second))
    }

    under_first = _mappings(client, headers, source_id)
    assert apply(client, headers, source_id, second).status_code == 202
    awaiting_reprocess = _mappings(client, headers, source_id)
    _ingest()
    under_second = _mappings(client, headers, source_id)
    edited = client.patch(
        f"/api/metric-mappings/{under_second[GLUCOSE]['id']}",
        json={"unit_id": metric_rule("lactate_conc", "g/L")["unit_id"]},
        headers=keyed(headers),
    )

    named = [
        {column: row["source_profile"] for column, row in rows.items()}
        for rows in (under_first, awaiting_reprocess, under_second)
    ]
    assert named == [
        {GLUCOSE: revision[1], SETPOINT: revision[1]},
        {GLUCOSE: None, SETPOINT: revision[2]},
        {GLUCOSE: revision[2], SETPOINT: revision[2]},
    ]
    assert edited.status_code == 200, edited.text
    assert (edited.json()["resolution_method"], edited.json()["source_profile"]) == (
        "manual",
        None,
    )


def test_applying_rules_refuses_an_old_revision_another_profile_or_layout_and_a_plain_source(
    profiling, client
):
    headers = profiling.session()
    staged_id, profile_id, first, source_id = ingested_under_rules(client, headers)
    _, foreign_profile = _approved_revision(
        client, headers, staged_id, LAYOUT, name="Other reader", channels=glucose_rules()
    )
    reread = document(["Time (h)", GLUCOSE, SETPOINT], [HOURS, value(), value()], missing=("NA",))
    _, other_layout = _approved_revision(
        client, headers, staged_id, reread, profile_id=profile_id, channels=glucose_rules()
    )
    etag = client.get(f"/api/source-profiles/{profile_id}", headers=headers).headers["ETag"]
    proposing = {**headers, "If-Match": etag}
    assert _propose(client, proposing, staged_id, LAYOUT, profile_id=profile_id).status_code == 201
    proposed = _profile(client, headers, profile_id)["revisions"][0]["id"]
    plain = _plain_upload(client, headers=keyed(headers))
    assert plain.status_code == 202, plain.text
    _ingest()
    plain_source = source_state(plain.json()["job_id"])["source_id"]

    refused = {
        "the pinned revision": apply(client, headers, source_id, first),
        "another profile": apply(client, headers, source_id, foreign_profile),
        "another layout": apply(client, headers, source_id, other_layout),
        "a proposal": apply(client, headers, source_id, proposed),
        "a plain source": apply(client, headers, plain_source, first),
    }

    assert {case: (row.status_code, row.json()["detail"]) for case, row in refused.items()} == {
        "the pinned revision": (
            409,
            {"code": "channel_rules_revision_not_newer", "channel_rules_revision_id": first},
        ),
        "another profile": (409, {"code": "channel_rules_profile_mismatch"}),
        "another layout": (409, {"code": "channel_rules_layout_mismatch"}),
        "a proposal": (409, {"code": "source_profile_revision_not_approved", "state": "proposed"}),
        "a plain source": (409, {"code": "channel_rules_source_unprofiled"}),
    }
    assert pins(source_id) == (first, first, 1)


def test_another_workspaces_source_or_revision_is_not_found_when_applying_rules(
    profiling, client, monkeypatch
):
    owner = profiling.session()
    staged_id, profile_id, first, source_id = ingested_under_rules(client, owner)
    _, second = _approved_revision(
        client, owner, staged_id, LAYOUT, profile_id=profile_id, channels={SETPOINT: IGNORE}
    )
    other = other_workspace()
    with Session(engine) as db:
        profile = SourceProfile(workspace_id=other, name="Foreign", created_by="user:x@y.z")
        db.add(profile)
        db.flush()
        revision = SourceProfileRevision(
            workspace_id=other,
            profile_id=profile.id,
            revision_number=1,
            body=json.dumps({"layout": LAYOUT}),
            proposed_by="user:x@y.z",
            example_sha256="a" * 64,
        )
        db.add(revision)
        db.commit()
        foreign = str(revision.id)
        db.execute(
            update(SourceProfileRevision)
            .where(SourceProfileRevision.id == revision.id)
            .values(
                state="approved",
                decided_by="user:x@y.z",
                decided_at=datetime.now(timezone.utc),
                approved_preview_digest="b" * 64,
            )
        )
        db.commit()

    foreign_revision = apply(client, owner, source_id, foreign)
    foreign_source = apply(client, other_session(), source_id, second)

    assert [
        (row.status_code, row.json()["detail"]) for row in (foreign_revision, foreign_source)
    ] == [
        NOT_FOUND,
        NOT_FOUND,
    ]
    assert pins(source_id) == (first, first, 1)


def test_a_delegated_credential_cannot_apply_channel_rules(delegated):
    client, _ = delegated
    secret, _ = _mint(client, role_ceiling="scientist")

    denied = apply(
        client,
        _bearer(secret),
        "00000000-0000-4000-8000-000000000001",
        "00000000-0000-4000-8000-000000000002",
    )

    assert (denied.status_code, denied.json()["detail"]) == (
        403,
        {"code": "delegated_route_denied"},
    )


def test_an_apply_that_read_the_pin_before_a_newer_apply_committed_refuses_as_not_newer(
    profiling, client, monkeypatch
):
    headers = profiling.session()
    staged_id, profile_id, first, source_id = ingested_under_rules(client, headers)
    _, second = _approved_revision(
        client, headers, staged_id, LAYOUT, profile_id=profile_id, channels={SETPOINT: IGNORE}
    )
    _, third = _approved_revision(
        client, headers, staged_id, LAYOUT, profile_id=profile_id, channels=glucose_rules()
    )
    visible = channel_rules_commands.visible_data_source

    def read_then_overtaken(db, workspace_id, data_source_id):
        source = visible(db, workspace_id, data_source_id)
        with Session(engine) as other:
            other.execute(
                update(DataSource)
                .where(DataSource.id == data_source_id)
                .values(channel_rules_revision_id=UUID(third))
            )
            other.commit()
        return source

    monkeypatch.setattr(channel_rules_commands, "visible_data_source", read_then_overtaken)
    refused = apply(client, headers, source_id, second)

    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        {"code": "channel_rules_revision_not_newer", "channel_rules_revision_id": third},
    )
    assert pins(source_id) == (first, third, 1)


@pytest.mark.parametrize("shape", ["correction", "worker"])
def test_applying_rules_races_a_source_then_run_writer(profiling, client, shape):
    headers = profiling.session()
    staged_id, profile_id, first, source_id = ingested_under_rules(client, headers)
    _, newer = _approved_revision(
        client, headers, staged_id, LAYOUT, profile_id=profile_id, channels=glucose_rules()
    )
    worker = shape == "worker"
    active_job_id = None
    with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as other:
        if worker:
            queued = client.post(
                f"/api/ingestions/{source_id}/reprocess",
                json={"change_reason": "recalibration"},
                headers=keyed(headers),
            )
            assert queued.status_code == 202, queued.text
            active_job_id = queued.json()["id"]
            claim = job_queue.claim(other, INGESTION_KIND, owner="channel-rules-test")
            assert claim is not None and str(claim.job_id) == active_job_id
            other.commit()

        run_id = other.scalars(
            select(DataSource.run_id)
            .where(DataSource.id == source_id)
            .with_for_update(read=True, key_share=worker)
        ).one()
        applying = pool.submit(apply, client, headers, source_id, newer)
        wait_for_blocked_session(other, completed=applying.done if worker else None)
        other.scalars(
            select(Run.id).where(Run.id == run_id).with_for_update(read=worker, key_share=worker)
        ).one()
        other.commit()
        response = applying.result(timeout=30)

    if worker:
        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "ingestion_already_active", response.text
        assert detail["job_id"] == active_job_id
        assert pins(source_id) == (first, first, 2)
    else:
        assert response.status_code == 202, response.text
        assert pins(source_id) == (first, newer, 2)


def test_rules_that_ignore_every_channel_a_source_holds_are_refused_and_keep_its_readings(
    profiling, client
):
    headers = profiling.session()
    layout = document(
        ["Time", "Tag", "Value"], [HOURS, {"role": "tag"}, value()], shape="long", units="none"
    )
    example = b"Time,Tag,Value\n0,One,5\n1,One,6\n0,Two,7\n1,Two,8\n"
    staged_id = _staged(client, headers, "example.csv", example)
    rules = {"One": metric_rule("glucose", "g/L"), "Two": metric_rule("glucose", "g/L")}
    profile_id, first = _approved_revision(client, headers, staged_id, layout, channels=rules)
    response = client.post(
        "/api/upload",
        data={"timezone": "UTC", "source_profile_revision_id": first},
        files={"file": ("one-only.csv", b"Time,Tag,Value\n0,One,5\n1,One,6\n", "text/csv")},
        headers=keyed(headers),
    )
    assert response.status_code == 202, response.text
    _ingest()
    source_id = source_state(response.json()["job_id"])["source_id"]
    _, second = _approved_revision(
        client,
        headers,
        staged_id,
        layout,
        profile_id=profile_id,
        channels={**rules, "One": {"action": "ignore", "reason": "not_wanted"}},
    )

    refused = apply(client, headers, source_id, second)

    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        {"code": "channel_rules_ignore_every_channel"},
    )
    assert pins(source_id) == (first, first, 1)
    with Session(engine) as db:
        assert _counted(db, source_id) == Counter({"One": 2})


def test_rules_that_read_a_channel_the_pinned_rules_ignored_are_applied(profiling, client):
    headers = profiling.session()
    staged_id, profile_id, first, source_id = ingested_under_rules(client, headers)
    swapped = {GLUCOSE: IGNORE, SETPOINT: metric_rule("temperature", "C")}
    _, second = _approved_revision(
        client, headers, staged_id, LAYOUT, profile_id=profile_id, channels=swapped
    )

    applied = apply(client, headers, source_id, second)

    assert applied.status_code == 202, applied.text
    _ingest()
    assert source_state(applied.json()["id"])["job"] == ("completed", None, None)
    assert pins(source_id) == (first, second, 2)


def test_the_database_never_moves_a_rules_pin_to_a_retired_profiles_revision(profiling, client):
    headers = profiling.session()
    staged_id, profile_id, first, source_id = ingested_under_rules(client, headers)
    _, second = _approved_revision(
        client, headers, staged_id, LAYOUT, profile_id=profile_id, channels=glucose_rules()
    )
    etag = client.get(f"/api/source-profiles/{profile_id}", headers=headers).headers["ETag"]
    retired = client.post(
        f"/api/source-profiles/{profile_id}/retire",
        headers=keyed({**headers, "If-Match": etag}),
    )
    assert retired.status_code == 200, retired.text

    with Session(engine) as db, pytest.raises(IntegrityError) as refused:
        db.execute(
            update(DataSource)
            .where(DataSource.id == source_id)
            .values(channel_rules_revision_id=UUID(second))
        )

    assert refused.value.orig.diag.constraint_name == "data_source_channel_rules_revision"
    assert pins(source_id) == (first, first, 1)


def test_a_kept_profile_unit_keeps_its_original_provenance_under_a_metric_only_rule(
    profiling,
    client,
):
    headers = profiling.session()
    adopt_default_units({"airflow_lpm": "mol/h"})
    air = "Air Flow"
    csv = b"Time (h),Air Flow\n0,1\n1,2\n"
    layout = document(["Time (h)", air], [HOURS, value()])
    staged_id = _staged(client, headers, "gas.csv", csv)
    rule = metric_rule("airflow_lpm", "SL/min 20°C 1 atm")
    profile_id, first = _approved_revision(client, headers, staged_id, layout, channels={air: rule})
    job_id = uploaded(client, headers, first, csv)
    _ingest()
    source = source_state(job_id)
    source_id = source["source_id"]
    mapping = _mappings(client, headers, source_id)[air]
    confirmed = client.post(f"/api/metric-mappings/{mapping['id']}/confirm", headers=keyed(headers))
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["source_profile"]["revision"]["id"] == first
    _, second = _approved_revision(
        client,
        headers,
        staged_id,
        layout,
        profile_id=profile_id,
        channels={air: {"action": "metric", "metric_id": rule["metric_id"]}},
    )

    applied = apply(client, headers, source_id, second)
    assert applied.status_code == 202, applied.text
    pending = _mappings(client, headers, source_id)[air]
    _ingest()

    after = _mappings(client, headers, source_id)[air]
    assert (pending["source_profile"], after["source_profile"]) == (None, None)
    assert (after["is_confirmed"], after["unit"]["symbol"]) == (True, "SL/min 20°C 1 atm")
    assert [
        (
            unit_evidence(ch)["unit_origin"],
            unit_evidence(ch)["source_profile_revision_id"],
        )
        for ch in channel_rows(source["run_id"], air)
    ] == [("profile", first)]
