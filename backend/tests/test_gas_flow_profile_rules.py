"""Source profiles bind gas flows through the same check as intake."""

import json
from dataclasses import replace
from datetime import datetime, timezone
from uuid import UUID

import pytest
from httpx2 import Response
from schemathesis.core.failures import FailureGroup
from schemathesis.specs.openapi import checks
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import IngestionJob, SourceProfileRevision, Unit
from app.schemas.profile_library import CatalogueRule
from app.services import profile_library
from app.services.scientific_catalog import metric_row_fingerprints, unit_tree_fingerprints
from tests.channel_rules_fixtures import source_state, uploaded
from tests.contract_conformance._harness import schema
from tests.layout_profile_fixtures import HOURS, TAG, document, value
from tests.profile_library_fixtures import CHIBIO, import_library_profile
from tests.unit_resolution_support import adopt_default_units, curated_codes, stored_unit_values
from tests.upload_fixtures import (
    _decide,
    _ingest,
    _preview,
    _profile,
    _propose,
    _staged,
    metric_rule,
)
from tests.upload_fixtures import previewing as previewing
from tests.upload_fixtures import profiling as profiling

pytestmark = pytest.mark.integration


@pytest.fixture
def profile_session(profiling):
    adopt_default_units({"airflow_lpm": "mol/h", "airflow_setpoint": "mol/h"})
    return profiling.session()


def _flow_example(client, headers, channel, *, units="in_header"):
    content = f"Time (h),{channel}\n0,1.0\n".encode()
    staged_id = _staged(client, headers, "flow.csv", content)
    layout = document(["Time (h)", channel], [HOURS, value()], units=units)
    return staged_id, layout, content


def _proposed_id(client, headers, staged_id, layout, **fields):
    created = _propose(client, headers, staged_id, layout, **fields)
    assert created.status_code == 201, created.text
    profile_id = created.json()["result"]["id"]
    return profile_id, _profile(client, headers, profile_id)["revisions"][0]["id"]


def _older_revision(revision_id, channel, rule, *, approved_digest=None):
    with Session(engine) as db:
        first = db.get_one(SourceProfileRevision, UUID(revision_id))
        body = json.loads(first.body)
        body["channels"] = {
            channel: {
                **rule,
                "metric_fingerprint": metric_row_fingerprints(db)[rule["metric_id"]],
                "unit_fingerprint": unit_tree_fingerprints(db)[rule["unit_id"]],
            }
        }
        older = SourceProfileRevision(
            profile_id=first.profile_id,
            workspace_id=first.workspace_id,
            revision_number=2 if approved_digest is None else 3,
            body=json.dumps(body),
            proposed_by=first.proposed_by,
            example_sha256=first.example_sha256,
            example_timezone=first.example_timezone,
            preview_digest=first.preview_digest,
            layout_signature=first.layout_signature,
            layout_fingerprint=first.layout_fingerprint,
        )
        db.add(older)
        db.flush()
        if approved_digest is not None:
            older.state = "approved"
            older.decided_at = datetime.now(timezone.utc)
            older.decided_by = first.proposed_by
            older.approved_preview_digest = approved_digest
        revision_id = str(older.id)
        db.commit()
    return revision_id


def _refused_preview(preview, channel, code):
    assert preview.status_code == 200, preview.text
    shown = preview.json()
    assert shown["refusal"] is not None, shown
    assert shown["refusal"]["code"] == code
    assert shown["refusal"]["context"]["column"] == channel
    assert shown["series"][0]["channel"] == channel
    assert shown["series"][0]["withheld"] == code
    return shown


def _refused_approval(approval, channel, code):
    assert approval.status_code == 409, approval.text
    detail = approval.json()["detail"]
    assert detail["code"] == "source_profile_preview_refused"
    assert detail["refusal"]["code"] == code
    assert detail["refusal"]["context"]["column"] == channel


@pytest.mark.core
def test_a_profile_supplies_the_reference_for_an_unqualified_flow(profile_session, client):
    channel = "Air Flow [Nl/min]"
    staged_id, layout, content = _flow_example(client, profile_session, channel)
    rules = {channel: metric_rule("airflow_lpm", "NL/min 0°C 1 atm")}
    preview = _preview(client, profile_session, staged_id, layout, "UTC", channels=rules)
    assert preview.status_code == 200, preview.text
    assert preview.json()["refusal"] is None

    profile_id, revision_id = _proposed_id(
        client, profile_session, staged_id, layout, channels=rules
    )
    approval = _decide(
        client,
        profile_session,
        profile_id,
        revision_id,
        source_file_id=staged_id,
        preview_digest=preview.json()["preview_digest"],
    )
    assert approval.status_code == 200, approval.text

    job_id = uploaded(client, profile_session, revision_id, content)
    _ingest()
    state = source_state(job_id)
    assert state["mappings"][channel] == ("profile", "airflow_lpm", "NL/min 0°C 1 atm", False, None)
    assert stored_unit_values(state["run_id"], "airflow_lpm") == (
        {"mol/h"},
        pytest.approx([2.676902004377556], rel=1e-9),
    )


@pytest.mark.parametrize(
    ("units", "channel", "stated", "wrong", "right"),
    [
        ("in_header", "Air Flow [sL/h]", "sL/h", "NL/min 0°C 1 atm", "SL/h 20°C 1 atm"),
        ("none", "Air Flow [sL/h]", "sL/h", "NL/min 0°C 1 atm", "SL/h 20°C 1 atm"),
        ("none", "Air Flow (Nl/min)", "Nl/min", "SL/h 20°C 1 atm", "NL/min 0°C 1 atm"),
        ("none", "Air Flow [mol/h]", "mol/h", "NL/min 0°C 1 atm", "mol/h"),
    ],
)
def test_a_profile_reference_that_disagrees_with_the_header_refuses_approval(
    profile_session, client, units, channel, stated, wrong, right
):
    staged_id, layout, _ = _flow_example(client, profile_session, channel, units=units)
    rules = {channel: metric_rule("airflow_lpm", wrong)}
    preview = _refused_preview(
        _preview(client, profile_session, staged_id, layout, "UTC", channels=rules),
        channel,
        "layout_unit_conflict",
    )
    assert preview["refusal"]["context"]["value"] == stated
    assert preview["refusal"]["context"]["declared_unit"] == wrong
    assert preview["series"][0]["binding"]["unit"]["symbol"] == wrong
    profile_id, revision_id = _proposed_id(
        client, profile_session, staged_id, layout, channels=rules
    )
    approval = _decide(
        client,
        profile_session,
        profile_id,
        revision_id,
        source_file_id=staged_id,
        preview_digest=preview["preview_digest"],
    )
    _refused_approval(approval, channel, "layout_unit_conflict")

    corrected = _preview(
        client,
        profile_session,
        staged_id,
        layout,
        "UTC",
        channels={channel: metric_rule("airflow_lpm", right)},
    )
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["refusal"] is None


@pytest.mark.parametrize("channel", ["Air Flow sL/h", "Air Flow [sL/h] output", "Air Flow (feed)"])
def test_a_profile_uses_its_unit_when_the_header_has_no_gas_unit_suffix(
    profile_session, client, channel
):
    staged_id, layout, _ = _flow_example(client, profile_session, channel, units="none")
    preview = _preview(
        client,
        profile_session,
        staged_id,
        layout,
        "UTC",
        channels={channel: metric_rule("airflow_lpm", "NL/min 0°C 1 atm")},
    )
    assert preview.status_code == 200, preview.text
    shown = preview.json()
    assert shown["refusal"] is None
    assert shown["series"][0]["binding"]["unit"]["symbol"] == "NL/min 0°C 1 atm"


def test_a_long_profile_checks_the_value_header_in_preview_and_ingestion(profile_session, client):
    channel = "Air Flow (Nl/min)"
    content = f"Time (h),Tag,Reading [sL/h]\n0,{channel},1.0\n".encode()
    staged_id = _staged(client, profile_session, "flow.csv", content)
    layout = document(
        ["Time (h)", "Tag", "Reading [sL/h]"], [HOURS, TAG, value()], shape="long", units="none"
    )
    rule = metric_rule("airflow_lpm", "NL/min 0°C 1 atm")
    preview = _refused_preview(
        _preview(client, profile_session, staged_id, layout, "UTC", channels={channel: rule}),
        channel,
        "layout_unit_conflict",
    )
    assert preview["refusal"]["context"]["value"] == "sL/h"
    _, first = _proposed_id(client, profile_session, staged_id, layout)
    approved = _older_revision(first, channel, rule, approved_digest=preview["preview_digest"])
    job_id = uploaded(client, profile_session, approved, content)
    _ingest(refusal="sL/h")
    response = client.get(f"/api/ingestions/{job_id}", headers=profile_session)
    assert response.status_code == 200, response.text
    assert (response.json()["status"], response.json()["error_code"]) == (
        "dead_letter",
        "layout_unit_conflict",
    )
    assert source_state(job_id)["mappings"] == {}


def test_a_setpoint_rule_refuses_measured_flow_and_ingests_under_the_setpoint_metric(
    profile_session, client
):
    channel = "Air Flow SP (SL/min 20°C 1 atm)"
    staged_id, layout, content = _flow_example(client, profile_session, channel)
    rule = metric_rule("airflow_lpm", "SL/min 20°C 1 atm")
    profile_id, first = _proposed_id(client, profile_session, staged_id, layout)
    revision_id = _older_revision(first, channel, rule)
    rejected = _refused_preview(
        _preview(client, profile_session, staged_id, layout, "UTC", channels={channel: rule}),
        channel,
        "channel_rule_setpoint_mismatch",
    )
    assert rejected["series"][0]["binding"] is None
    approval = _decide(
        client,
        profile_session,
        profile_id,
        revision_id,
        source_file_id=staged_id,
        preview_digest=rejected["preview_digest"],
    )
    _refused_approval(approval, channel, "channel_rule_setpoint_mismatch")

    corrected = {channel: metric_rule("airflow_setpoint", "SL/min 20°C 1 atm")}
    preview = _preview(client, profile_session, staged_id, layout, "UTC", channels=corrected)
    assert preview.status_code == 200, preview.text
    assert preview.json()["refusal"] is None
    profile_id, revision_id = _proposed_id(
        client, profile_session, staged_id, layout, channels=corrected, name="Setpoint"
    )
    approval = _decide(
        client,
        profile_session,
        profile_id,
        revision_id,
        source_file_id=staged_id,
        preview_digest=preview.json()["preview_digest"],
    )
    assert approval.status_code == 200, approval.text
    job_id = uploaded(client, profile_session, revision_id, content)
    _ingest()
    run_id = source_state(job_id)["run_id"]
    assert curated_codes(run_id) == {"airflow_setpoint"}
    assert stored_unit_values(run_id, "airflow_setpoint") == (
        {"mol/h"},
        pytest.approx([2.494271814756027], rel=1e-9),
    )


def test_a_legacy_setpoint_rule_fails_ingestion_without_retry(profile_session, client):
    channel = "Air Flow SP (SL/min 20°C 1 atm)"
    staged_id, layout, content = _flow_example(client, profile_session, channel)
    rule = metric_rule("airflow_lpm", "SL/min 20°C 1 atm")
    _, first = _proposed_id(client, profile_session, staged_id, layout)
    preview = _refused_preview(
        _preview(client, profile_session, staged_id, layout, "UTC", channels={channel: rule}),
        channel,
        "channel_rule_setpoint_mismatch",
    )
    message = (
        "Column 'Air Flow SP (SL/min 20°C 1 atm)' is a setpoint and requires a setpoint metric."
    )
    assert preview["refusal"]["message"] == message

    approved = _older_revision(first, channel, rule, approved_digest=preview["preview_digest"])
    job_id = uploaded(client, profile_session, approved, content)
    _ingest(refusal="requires a setpoint metric")
    response = client.get(f"/api/ingestions/{job_id}", headers=profile_session)
    assert response.status_code == 200, response.text
    job = response.json()
    assert (job["status"], job["error_code"], job["safe_error_message"], job["retry_allowed"]) == (
        "dead_letter",
        "channel_rule_setpoint_mismatch",
        message,
        False,
    )


@pytest.mark.parametrize("revise", [False, True], ids=["create", "revise"])
@pytest.mark.parametrize(
    ("channel", "unit", "field", "reason"),
    [
        ("Air Flow SP [sL/h]", "SL/h 20°C 1 atm", "metric_id", "setpoint_needs_setpoint_metric"),
        ("Air Flow [%]", "%", "unit_id", "gas_unit_not_molar_flow"),
    ],
)
def test_profile_proposals_refuse_an_invalid_flow_rule(
    profile_session, client, channel, unit, field, reason, revise
):
    staged_id, layout, _ = _flow_example(client, profile_session, channel)
    rules = {channel: metric_rule("airflow_lpm", unit)}
    headers = profile_session
    profile_id = None
    path, path_parameters = "/api/source-profiles", None
    if revise:
        created = _propose(client, headers, staged_id, layout)
        assert created.status_code == 201, created.text
        profile_id = created.json()["result"]["id"]
        headers = {**headers, "If-Match": created.headers["ETag"]}
        path = "/api/source-profiles/{profile_id}/revisions"
        path_parameters = {"profile_id": profile_id}
    refused = _propose(client, headers, staged_id, layout, profile_id=profile_id, channels=rules)

    assert refused.status_code == 422, refused.text
    detail = {
        "code": "channel_rule_invalid",
        "channel": channel,
        "field": field,
    }
    assert refused.json()["detail"] == {**detail, "reason": reason}
    case = schema[path]["post"].Case(path_parameters=path_parameters)
    case.validate_response(refused, checks=[checks.response_schema_conformance])
    missing = {channel: {**rules[channel], field: "00000000-0000-4000-8000-000000000001"}}
    unresolved = _propose(
        client, headers, staged_id, layout, profile_id=profile_id, channels=missing
    )
    assert (unresolved.status_code, unresolved.json()["detail"]) == (422, detail)
    case.validate_response(unresolved, checks=[checks.response_schema_conformance])
    invalid_reason = Response(
        422, json={"detail": {**detail, "reason": "unknown"}}, request=refused.request
    )
    invalid_reason.elapsed = refused.elapsed
    with pytest.raises(FailureGroup, match="violates schema"):
        case.validate_response(invalid_reason, checks=[checks.response_schema_conformance])


def test_a_standalone_volumetric_unit_refuses_profile_approval_and_stores_no_mapping(
    profile_session, client
):
    with Session(engine) as db:
        db.add(Unit(symbol="Nl/min", name="Normal liters per minute", unit_type="volumetric_flow"))
        db.commit()
    channel = "Air Flow (Nl/min)"
    staged_id, layout, content = _flow_example(client, profile_session, channel)
    rule = metric_rule("airflow_lpm", "Nl/min")
    profile_id, first = _proposed_id(client, profile_session, staged_id, layout)
    revision_id = _older_revision(first, channel, rule)
    preview = _refused_preview(
        _preview(client, profile_session, staged_id, layout, "UTC", channels={channel: rule}),
        channel,
        "layout_unit_conflict",
    )
    assert preview["refusal"]["context"]["reason"] == "gas_unit_not_molar_flow"
    approval = _decide(
        client,
        profile_session,
        profile_id,
        revision_id,
        source_file_id=staged_id,
        preview_digest=preview["preview_digest"],
    )
    _refused_approval(approval, channel, "layout_unit_conflict")

    approved_id = _older_revision(first, channel, rule, approved_digest=preview["preview_digest"])
    job_id = uploaded(client, profile_session, approved_id, content)
    _ingest(refusal="is outside the molar-flow catalog")
    state = source_state(job_id)
    assert state["mappings"] == {}
    assert curated_codes(state["run_id"]) == set()
    with Session(engine) as db:
        detail = db.get_one(IngestionJob, UUID(job_id)).error_detail
        assert detail is not None
        assert (detail["code"], detail["column"]) == ("layout_unit_conflict", "Air Flow (Nl/min)")


def test_a_unitless_column_refusal_attributes_the_unit_to_the_rule(profile_session, client):
    staged_id, layout, _ = _flow_example(client, profile_session, "Air Flow")
    rules = {"Air Flow": metric_rule("airflow_lpm", "%")}
    preview = _refused_preview(
        _preview(client, profile_session, staged_id, layout, "UTC", channels=rules),
        "Air Flow",
        "layout_unit_conflict",
    )
    refusal = preview["refusal"]
    assert "value" not in refusal["context"]
    assert refusal["context"]["declared_unit"] == "%"
    assert refusal["message"] == (
        "Column 'Air Flow': the rule unit '%' for airflow_lpm is outside the molar-flow catalog."
    )


def test_library_import_reports_invalid_flow_rules(profile_session, client, monkeypatch):
    entry = profile_library.entry(CHIBIO)
    channels = {
        "Air Flow SP": CatalogueRule(action="metric", metric="airflow_lpm", unit="mol/h"),
        "Air Flow [%]": CatalogueRule(action="metric", metric="airflow_lpm", unit="%"),
    }
    revised = replace(entry, profile=entry.profile.model_copy(update={"channels": channels}))
    monkeypatch.setattr(profile_library, "entry", lambda _: revised)
    staged_id, _, _ = _flow_example(client, profile_session, "Air Flow [%]")

    refused = import_library_profile(client, profile_session, staged_id)

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == {
        "code": "library_rules_unresolved",
        "rules": [
            {
                "channel": "Air Flow SP",
                "field": "metric",
                "value": "airflow_lpm",
                "reason": "setpoint_needs_setpoint_metric",
            },
            {
                "channel": "Air Flow [%]",
                "field": "unit",
                "value": "%",
                "reason": "gas_unit_not_molar_flow",
            },
        ],
    }
    operation = schema["/api/source-profiles/library/{entry}/import"]["post"]
    operation.Case(path_parameters={"entry": CHIBIO}).validate_response(
        refused, checks=[checks.response_schema_conformance]
    )
