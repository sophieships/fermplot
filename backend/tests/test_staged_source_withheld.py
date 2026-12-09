"""A preview withholds each series exactly as run data withholds its ingested readings (#2036)."""

import json
from uuid import UUID

import pytest
from sqlalchemy import cast, null, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.core.layout_profile.grammar import canonical_json
from app.db.database import engine
from app.models.domain import MeasurementNormalized, MeasurementType
from app.services.scientific_catalog import unit_evidence_fingerprints
from tests.channel_eligibility_fixtures import measurement_ineligibility_reason
from tests.layout_profile_fixtures import HOURS, profile, value
from tests.unit_resolution_support import activate_ph_plan, create_run, run_data_admission
from tests.upload_fixtures import (
    _approved_revision,
    _ingest,
    _previewed,
    _promote,
    _promoted,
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

CASES = {
    "a resolved unit": ("Temp (°C)", None, None, True),
    "no unit and no plan": ("pH", None, "reported_unit_missing", True),
    "no unit and a plan withholding it": ("pH", "withhold", "reported_unit_missing", True),
    "no unit and a plan adopting the canonical unit": ("pH", "adopt_canonical", None, True),
    "an unresolved unit symbol": ("Temp (zorp)", None, "reported_unit_unresolved", False),
    "a unit of another dimension": ("Temp (g/L)", None, "reported_unit_incompatible", False),
    "a metric with no canonical unit": ("CO2 (%)", None, "unit_evidence_unreviewed", True),
    "a fuzzy match": ("Glucosee (mg/L)", None, "mapping_unconfirmed", True),
}
RULED = {
    "a fuzzy header its rule binds": ("Glucosee (mg/L)", ("glucose", "mg/L"), None, True),
    "a rule naming a unit of another dimension": (
        "Reactor temp",
        ("temperature", "g/L"),
        "reported_unit_incompatible",
        False,
    ),
}


def _review_ph() -> None:
    with Session(engine) as db:
        ph = db.scalars(select(MeasurementType).where(MeasurementType.code == "ph")).one()
        ph.is_reviewed = True
        db.commit()


def _stored_reasons(job_id: str) -> set[str | None]:
    # Curation keeps unresolved and incompatible rows out of measurements, so the case reads
    # each stored row as the measurement curation copies from it.
    with Session(engine) as db:
        curated = (
            select(
                MeasurementNormalized.id,
                MeasurementNormalized.measurement_type_id,
                MeasurementNormalized.measurement_type_version,
                MeasurementNormalized.unit_id,
                cast(null(), JSONB).label("measurement_metadata"),
            )
            .where(MeasurementNormalized.job_id == UUID(job_id))
            .subquery()
        )
        reason = measurement_ineligibility_reason(
            curated.c, MeasurementNormalized, unit_fingerprints=unit_evidence_fingerprints(db)
        )
        return set(
            db.scalars(
                select(reason)
                .select_from(curated)
                .join(MeasurementNormalized, MeasurementNormalized.id == curated.c.id)
            )
        )


def _previewed_ph(client, headers, staged_id) -> dict:
    return _previewed(
        client, headers, staged_id, profile(["Time (h)", "pH"], [HOURS, value()]), "UTC"
    )


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_preview_withholds_each_series_as_run_data_withholds_its_readings(
    previewing, client, case
):
    header, plan, reason, curated = CASES[case]
    if plan is not None:
        _review_ph()
        activate_ph_plan(plan)
    staged_id = _staged(
        client, previewing, "withheld.csv", f"Time (h),{header}\n0,7\n1,8\n".encode()
    )
    layout = profile(["Time (h)", header], [HOURS, value()])

    (series,) = _previewed(client, previewing, staged_id, layout, "UTC")["series"]
    run_id = create_run(f"withheld {case}")
    job_id = _promoted(client, previewing, staged_id, layout, "UTC", run_id)
    _ingest()

    values, exclusions = run_data_admission(client, previewing["Authorization"], run_id)
    reported = [(code, None, len(read)) for code, read in values.items()] + exclusions
    shown = (series["binding"]["metric"]["code"], series["withheld"], series["record_count"])
    assert (series["withheld"], _stored_reasons(job_id)) == (reason, {reason})
    assert reported == ([shown] if curated else [])


def test_the_preview_digest_follows_whether_a_series_would_be_withheld(previewing, client):
    _review_ph()
    staged_id = _staged(client, previewing, "ph.csv", b"Time (h),pH\n0,7\n1,8\n")

    first = _previewed_ph(client, previewing, staged_id)
    activate_ph_plan("withhold")
    withholding = _previewed_ph(client, previewing, staged_id)
    activate_ph_plan("adopt_canonical")
    adopting = _previewed_ph(client, previewing, staged_id)

    assert [preview["series"][0]["withheld"] for preview in (first, withholding, adopting)] == [
        "reported_unit_missing",
        "reported_unit_missing",
        None,
    ]
    assert first["preview_digest"] == withholding["preview_digest"]
    assert withholding["preview_digest"] != adopting["preview_digest"]


@pytest.mark.parametrize("case", sorted(RULED))
def test_a_channel_bound_by_its_rule_is_withheld_as_run_data_withholds_it(profiling, client, case):
    header, (code, symbol), reason, curated = RULED[case]
    headers = profiling.session()
    staged_id = _staged(client, headers, "ruled.csv", f"Time (h),{header}\n0,7\n1,8\n".encode())
    layout = json.loads(canonical_json(profile(["Time (h)", header], [HOURS, value()])))
    channels = {header: metric_rule(code, symbol)}

    preview = client.post(
        f"/api/source-files/{staged_id}/preview",
        json={"layout_profile": layout, "timezone": "UTC", "channels": channels},
        headers=headers,
    )
    (series,) = preview.json()["series"]
    _, revision_id = _approved_revision(client, headers, staged_id, layout, channels=channels)
    run_id = create_run(f"ruled {case}")
    promoted = _promote(client, headers, staged_id, run_id, source_profile_revision_id=revision_id)
    assert promoted.status_code == 202, promoted.text
    _ingest()

    key = profiling.admin["Authorization"]
    values, exclusions = run_data_admission(client, key, run_id)
    reported = [(code, None, len(read)) for code, read in values.items()] + exclusions
    shown = (series["binding"]["metric"]["code"], series["withheld"], series["record_count"])
    assert series["binding"]["method"] == "profile"
    assert (series["withheld"], _stored_reasons(promoted.json()["job_id"])) == (reason, {reason})
    assert reported == ([shown] if curated else [])
