"""A channel rule that names no unit binds its metric in the unit the channel states (#2510)."""

from collections import Counter
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import MeasurementType, Unit
from app.services import source_profiles
from tests.channel_rules_fixtures import (
    STALE,
    revision_channels,
    rules_upload,
    source_state,
    uploaded,
)
from tests.layout_profile_fixtures import HOURS, TAG, document, value
from tests.unit_resolution_support import (
    adopt_default_units,
    keyed,
    mapping_for,
    normalized_rows,
    stored_unit_values,
    unit_evidence,
)
from tests.upload_fixtures import (
    _approved_revision,
    _decide,
    _ingest,
    _preview,
    _profile,
    _propose,
    _staged,
    metric_rule,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
from tests.upload_fixtures import (
    profiling as profiling,
)

pytestmark = pytest.mark.integration

STANDARD = "SL/min 20°C 1 atm"
AIR, O2 = f"Air Flow ({STANDARD})", "O2 Flow (Nl/min)"
CSV = f"Time (h),{AIR},{O2}\n0,1.0,0.5\n1,1.0,0.5\n".encode()
LAYOUT = document(["Time (h)", AIR, O2], [HOURS, value(), value()])


def _metric_only(code: str) -> dict[str, str]:
    with Session(engine) as db:
        metric_id = db.scalar(select(MeasurementType.id).where(MeasurementType.code == code))
    return {"action": "metric", "metric_id": str(metric_id)}


def _approved(client, headers, rules: dict) -> tuple[str, str]:
    adopt_default_units({"airflow_lpm": "mol/h", "o2_flow": "mol/h"})
    staged_id = _staged(client, headers, "gas.csv", CSV)
    return _approved_revision(client, headers, staged_id, LAYOUT, channels=rules)


def test_a_rule_naming_no_unit_binds_its_metric_in_the_stated_unit_or_leaves_it_to_review(
    profiling, client
):
    headers = profiling.session()
    rules = {AIR: _metric_only("airflow_lpm"), O2: _metric_only("o2_flow")}
    profile_id, revision_id = _approved(client, headers, rules)

    pinned = revision_channels(client, headers, profile_id, revision_id)
    job_id = uploaded(client, headers, revision_id, CSV)
    _ingest()

    source = source_state(job_id)
    mappings = client.get(
        f"/api/data-sources/{source['source_id']}/metric-mappings", headers=headers
    ).json()["mappings"]
    assert {name: (rule["unit_id"], rule["unit_fingerprint"]) for name, rule in pinned.items()} == {
        AIR: (None, None),
        O2: (None, None),
    }
    assert all(rule["metric_fingerprint"] for rule in pinned.values())
    assert source["job"] == ("completed", None, None)
    assert source["mappings"] == {
        AIR: ("profile", "airflow_lpm", STANDARD, False, None),
        O2: ("profile", "o2_flow", None, False, None),
    }
    o2 = mapping_for(source["run_id"], O2)
    assert (o2.unit_resolution, o2.unit_symbol_raw) == ("explicit_unresolved", "Nl/min")
    assert source["rows"]["curated"] == Counter({AIR: 2})
    assert stored_unit_values(source["run_id"], "airflow_lpm") == (
        {"mol/h"},
        pytest.approx([2.494271814756027, 2.494271814756027], rel=1e-9),
    )
    evidence = unit_evidence(normalized_rows(source["run_id"], AIR)[0])
    assert (evidence["unit_origin"], evidence["source_profile_revision_id"]) == (
        "header",
        revision_id,
    )
    assert {
        row["original_column"]: row["source_profile"]["revision"]["id"] for row in mappings
    } == {
        AIR: revision_id,
        O2: revision_id,
    }


@pytest.fixture
def long_setpoint(profiling, client):
    """Stage a long table with a setpoint-marked value header and one non-flow tag."""
    adopt_default_units({"airflow_lpm": "mol/h"})
    headers = profiling.session()
    value_header = "Flow Setpoint [SL/h 20°C 1 atm]"
    content = (
        f"Time (h),Tag,{value_header},Unit\n0,Air Flow,1.0,SL/h 20°C 1 atm\n0,Temperature,37,C\n"
    ).encode()
    staged_id = _staged(client, headers, "flow.csv", content)
    layout = document(
        ["Time (h)", "Tag", value_header, "Unit"],
        [HOURS, TAG, value(), {"role": "unit"}],
        shape="long",
        units="none",
    )
    return headers, staged_id, layout, content


def test_a_metric_only_rule_refuses_a_setpoint_marked_long_value_header(client, long_setpoint):
    headers, staged_id, layout, _ = long_setpoint
    channels = {"Air Flow": _metric_only("airflow_lpm")}
    preview = _preview(client, headers, staged_id, layout, "UTC", channels=channels)
    assert preview.status_code == 200, preview.text
    shown = preview.json()
    assert shown["refusal"] is not None, shown
    assert shown["refusal"]["code"] == "channel_rule_setpoint_mismatch"
    assert shown["refusal"]["context"]["column"] == "Air Flow"
    assert shown["series"][0]["binding"] is None


def test_rule_free_preview_leaves_a_setpoint_marked_long_channel_unbound(client, long_setpoint):
    headers, staged_id, layout, _ = long_setpoint

    preview = _preview(client, headers, staged_id, layout, "UTC")

    assert preview.status_code == 200, preview.text
    shown = preview.json()
    assert shown["refusal"] is None
    binding = shown["series"][0]["binding"]
    assert (binding["metric"], binding["method"], binding["unit_resolution"]) == (
        None,
        "unresolved",
        "explicit_unresolved",
    )


@pytest.fixture
def ingested_long_setpoint(client, long_setpoint):
    """Ingest the staged table under a profile with no channel rules."""
    headers, staged_id, layout, content = long_setpoint
    _, revision_id = _approved_revision(client, headers, staged_id, layout)
    job_id = uploaded(client, headers, revision_id, content)
    _ingest()
    return headers, source_state(job_id)


def test_rule_free_ingestion_leaves_a_setpoint_marked_long_channel_unbound(ingested_long_setpoint):
    _, source = ingested_long_setpoint

    assert source["job"] == ("completed", None, None)
    assert source["mappings"]["Air Flow"] == ("unresolved", None, None, False, None)
    assert source["rows"]["curated"] == Counter({"Temperature": 1})


def test_clearing_the_unit_does_not_let_a_mapping_bind_a_long_setpoint(
    client, ingested_long_setpoint
):
    headers, source = ingested_long_setpoint
    mapping = mapping_for(source["run_id"], "Air Flow")

    response = client.patch(
        f"/api/metric-mappings/{mapping.id}",
        json={"measurement_type_code": "airflow_lpm", "clear_unit": True},
        headers=keyed(headers),
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "mapping_setpoint_requires_setpoint_metric"
    assert mapping_for(source["run_id"], "Air Flow").measurement_type_id is None


def test_a_rule_naming_no_unit_goes_stale_only_with_its_metric_and_names_no_unit(profiling, client):
    headers = profiling.session()
    air, o2 = metric_rule("airflow_lpm", STANDARD), _metric_only("o2_flow")
    _, revision_id = _approved(client, headers, {AIR: air, O2: o2})
    with Session(engine) as db:
        molar_flow = db.scalars(select(Unit).where(Unit.symbol == "mol/h")).one()
        db.add(
            Unit(
                id=uuid4(),
                symbol="kmol/h",
                name="kilomoles per hour",
                unit_type=molar_flow.unit_type,
                base_unit_id=molar_flow.id,
                conversion_factor_numerator=1000,
                conversion_factor_denominator=1,
            )
        )
        db.execute(
            update(MeasurementType)
            .where(MeasurementType.code == "o2_flow")
            .values(description="Oxygen flow as the mass flow controller reports it")
        )
        db.commit()

    refused = rules_upload(client, headers, revision_id, CSV)

    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        {
            "code": STALE,
            "rules": [
                {
                    "channel": AIR,
                    "metric_id": air["metric_id"],
                    "unit_id": air["unit_id"],
                    "stale": ["unit"],
                },
                {"channel": O2, "metric_id": o2["metric_id"], "unit_id": None, "stale": ["metric"]},
            ],
        },
    )


def test_a_rule_pinning_a_unit_tree_it_does_not_name_is_an_invalid_request(previewing, client):
    staged_id = _staged(client, previewing, "gas.csv", CSV)
    rule = {**_metric_only("o2_flow"), "unit_fingerprint": "a" * 64}

    response = client.post(
        f"/api/source-files/{staged_id}/preview",
        json={"layout_profile": LAYOUT, "timezone": "UTC", "channels": {O2: rule}},
        headers=previewing,
    )

    assert (response.status_code, response.json()) == (
        422,
        {
            "detail": {
                "code": "invalid_source_file_request",
                "message": "Check the request fields and try again.",
            }
        },
    )


def test_approval_checks_a_metric_only_channels_unit_factor_again_in_the_write_phase(
    profiling,
    client,
    monkeypatch,
):
    headers = profiling.session()
    adopt_default_units({"airflow_lpm": "mol/h"})
    staged_id = _staged(client, headers, "gas.csv", CSV)
    proposed = _propose(
        client,
        headers,
        staged_id,
        LAYOUT,
        channels={
            AIR: _metric_only("airflow_lpm"),
        },
    )
    assert proposed.status_code == 201, proposed.text
    profile_id = proposed.json()["result"]["id"]
    revision = _profile(client, headers, profile_id)["revisions"][0]
    check = source_profiles.check_approval

    def check_then_change_factor(*args, **kwargs):
        checked = check(*args, **kwargs)
        with Session(engine) as writer:
            writer.execute(
                update(Unit)
                .where(Unit.symbol == STANDARD)
                .values(conversion_factor_numerator=3, conversion_factor_denominator=1)
            )
            writer.commit()
        return checked

    monkeypatch.setattr(source_profiles, "check_approval", check_then_change_factor)
    refused = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=revision["preview_digest"],
        source_file_id=staged_id,
    )

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == {"code": "preview_digest_mismatch"}
    current = _profile(client, headers, profile_id)["revisions"][0]
    assert (current["state"], current["approved_preview_digest"]) == ("proposed", None)
