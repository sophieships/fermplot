"""A preview withholds each series exactly as run data withholds its ingested readings (#2036)."""

import json
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.layout_profile.grammar import canonical_json
from app.db.database import engine
from app.models.domain import MeasurementChannel, MeasurementType
from app.services.scientific_catalog import unit_evidence_fingerprints
from tests.channel_eligibility_fixtures import channel_point_reasons
from tests.layout_profile_fixtures import HOURS, TAG, document, profile, value
from tests.unit_resolution_support import (
    activate_ph_plan,
    choose_mapping_and_reprocess,
    create_run,
    mapping_for,
    run_data_admission,
)
from tests.upload_fixtures import (
    _approved_revision,
    _ingest,
    _preview,
    _previewed,
    _promote,
    _promoted,
    _staged,
    catalogue_admin,
    metric_rule,
)
from tests.upload_fixtures import (
    previewing as previewing,
)
from tests.upload_fixtures import (
    profiling as profiling,
)

pytestmark = pytest.mark.integration

SERIES = {
    "pH": ("ph", None),
    "DO (percent)": ("do", "reported_unit_unresolved"),
    "CO2 (%)": ("co2_percent", "unit_evidence_unreviewed"),
}
RULED = {
    "Glucosee (mg/L)": (("glucose", "mg/L"), None),
    "Reactor temp": (("temperature", "g/L"), "reported_unit_incompatible"),
}


def _review_ph() -> None:
    with Session(engine) as db:
        ph = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        ph.is_reviewed = True
        db.commit()


def _stored_reasons(run_id: str) -> dict[str, set[str | None]]:
    """Return the stored reasons of each channel the run holds, by column."""
    with Session(engine) as db:
        columns = {
            channel.acquisition_source_segment_id: channel.column_name
            for channel in db.scalars(
                select(MeasurementChannel).where(MeasurementChannel.run_id == UUID(run_id))
            )
        }
        reasons: dict[str, set[str | None]] = {}
        points = channel_point_reasons(db, UUID(run_id), unit_evidence_fingerprints(db))
        for (segment, _row), reason in points.items():
            reasons.setdefault(columns[segment], set()).add(reason)
        return reasons


def _csv(headers) -> bytes:
    columns = list(headers)
    rows = [f"{hour}," + ",".join([str(7 + hour)] * len(columns)) for hour in (0, 1)]
    return "\n".join([",".join(["Time (h)", *columns]), *rows, ""]).encode()


def _assert_withheld_alike(client, auth, run_id, series, expected) -> None:
    """The preview, the stored channels and run data withhold the same series.

    An unknown unit or one of another dimension stores no channel, so run data does not name it.
    """
    values, exclusions = run_data_admission(client, auth, run_id)
    reported = [(code, None, len(read)) for code, read in values.items()] + exclusions
    shown = {
        row["channel"]: (row["binding"]["metric"]["code"], row["withheld"], row["record_count"])
        for row in series
    }
    assert {column: row[1] for column, row in shown.items()} == expected
    stored = {
        column: reason
        for column, reason in expected.items()
        if reason not in ("reported_unit_incompatible", "reported_unit_unresolved")
    }
    assert _stored_reasons(run_id) == {column: {reason} for column, reason in stored.items()}
    assert sorted(reported, key=str) == sorted((shown[column] for column in stored), key=str)


def test_a_preview_withholds_each_series_as_run_data_withholds_its_readings(previewing, client):
    _review_ph()
    activate_ph_plan("withhold")
    staged_id = _staged(client, previewing, "withheld.csv", _csv(SERIES))
    layout = profile(["Time (h)", *SERIES], [HOURS, *[value()] * len(SERIES)])
    withholding = _previewed(client, previewing, staged_id, layout, "UTC")
    activate_ph_plan("adopt_canonical")

    preview = _previewed(client, previewing, staged_id, layout, "UTC")
    series = preview["series"]
    run_id = create_run("withheld")
    _promoted(client, previewing, staged_id, layout, "UTC", run_id)
    _ingest()

    assert {row["channel"]: row["binding"]["metric"]["code"] for row in series} == {
        column: code for column, (code, _reason) in SERIES.items()
    }
    expected = {column: reason for column, (_code, reason) in SERIES.items()}
    assert {row["channel"]: row["withheld"] for row in withholding["series"]} == {
        **expected,
        "pH": "reported_unit_missing",
    }
    assert withholding["preview_digest"] != preview["preview_digest"]
    _assert_withheld_alike(client, previewing["Authorization"], run_id, series, expected)


def test_a_channel_bound_by_its_rule_is_withheld_as_run_data_withholds_it(profiling, client):
    headers = profiling.session()
    staged_id = _staged(client, headers, "ruled.csv", _csv(RULED))
    columns = [HOURS, *[value()] * len(RULED)]
    layout = json.loads(canonical_json(profile(["Time (h)", *RULED], columns)))
    channels = {column: metric_rule(*rule) for column, (rule, _reason) in RULED.items()}

    preview = client.post(
        f"/api/source-files/{staged_id}/preview",
        json={"layout_profile": layout, "timezone": "UTC", "channels": channels},
        headers=headers,
    )
    series = preview.json()["series"]
    _, revision_id = _approved_revision(client, headers, staged_id, layout, channels=channels)
    run_id = create_run("ruled")
    promoted = _promote(client, headers, staged_id, run_id, source_profile_revision_id=revision_id)
    assert promoted.status_code == 202, promoted.text
    _ingest()

    assert {row["binding"]["method"] for row in series} == {"profile"}
    expected = {column: reason for column, (_rule, reason) in RULED.items()}
    _assert_withheld_alike(client, profiling.admin["Authorization"], run_id, series, expected)


def _new_sugar_metric(profiling, client, *, classified=True):
    catalogue_admin(profiling.admin)
    created = client.post(
        "/api/metrics",
        headers=profiling.admin,
        json={
            "display_name": "Broth sugar",
            "measurement_category": "offline_assay",
            **({"quantity_kind": "concentration", "species": "glucose"} if classified else {}),
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["code"]


@pytest.mark.parametrize(
    ("shape", "column", "unit", "admitted"),
    [
        ("wide", "Sugar assay (g/L)", "g/L", True),
        ("wide", "Sugar assay", "g/L", False),
        ("wide", "Sugar assay (L)", "L", False),
        ("long", "Sugar assay (g/L)", "g/L", True),
        ("long", "Sugar assay (mg/L)", "g/L", False),
    ],
)
def test_reviewed_file_unit_on_a_new_metric_reaches_run_data(
    profiling, client, shape, column, unit, admitted
):
    headers = profiling.session()
    if shape == "long":
        data = f"Time,Tag,Value\n0,{column},2.5\n1,{column},1.25\n".encode()
        layout = document(
            ["Time", "Tag", "Value"], [HOURS, TAG, value()], shape="long", units="none"
        )
    else:
        data = f"Time (h),{column}\n0,2.5\n1,1.25\n".encode()
        layout = document(["Time (h)", column], [HOURS, value()])
    staged_id = _staged(client, headers, "sugar.csv", data)
    code = _new_sugar_metric(profiling, client)
    headers = profiling.session()
    channels = {column: metric_rule(code, unit)}
    preview = _preview(client, headers, staged_id, layout, "UTC", channels=channels)
    _, revision = _approved_revision(client, headers, staged_id, layout, channels=channels)
    run_id = create_run("sugar")
    response = _promote(client, headers, staged_id, run_id, source_profile_revision_id=revision)
    assert response.status_code == 202, response.text
    _ingest()

    expected = (
        ({code: [2.5, 1.25]}, []) if admitted else ({}, [(code, "unit_evidence_unreviewed", 2)])
    )
    assert run_data_admission(client, profiling.admin["Authorization"], run_id) == expected
    assert preview.json()["series"][0]["withheld"] == (
        None if admitted else "unit_evidence_unreviewed"
    )


@pytest.mark.parametrize("classified", [True, False])
def test_confirming_a_tag_reuses_its_reported_unit_only_for_a_classified_metric(
    profiling, client, classified
):
    code = _new_sugar_metric(profiling, client, classified=classified)
    headers = profiling.session()
    column = "Sugar assay (g/L)"
    data = f"Time,Tag,Value\n0,{column},2.5\n1,{column},1.25\n".encode()
    staged_id = _staged(client, headers, "tags.csv", data)
    layout = profile(["Time", "Tag", "Value"], [HOURS, TAG, value()], shape="long", units="none")
    run_id = create_run("tagged")
    _promoted(client, headers, staged_id, layout, "UTC", run_id)
    _ingest()
    mapping = mapping_for(run_id, column)
    assert mapping.unit_symbol_raw == "g/L"
    auth = profiling.admin["Authorization"]
    choose_mapping_and_reprocess(
        client,
        auth,
        run_id,
        column,
        mapping.data_source_id,
        {"measurement_type_code": code, "unit_symbol": "g/L"},
    )
    expected = (
        ({code: [2.5, 1.25]}, []) if classified else ({}, [(code, "unit_evidence_unreviewed", 2)])
    )
    assert run_data_admission(client, auth, run_id) == expected
