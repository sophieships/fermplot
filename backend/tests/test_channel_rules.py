"""Channel rules in a source profile revision, applied at preview and normalisation (#2042)."""

import json
from collections import Counter
from uuid import UUID

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api import upload_options
from app.core.layout_profile.grammar import parse_profile
from app.db.database import engine
from app.models.domain import (
    DataSource,
    IngestionJob,
    Measurement,
    MeasurementNormalized,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Unit,
)
from app.services.scientific_eligibility import EVIDENCE_KEY
from tests.layout_profile_fixtures import HOURS, document, value
from tests.unit_resolution_support import keyed, run_data_admission
from tests.upload_fixtures import (
    _approved_revision,
    _decide,
    _ingest,
    _profile,
    _propose,
    _row_counts,
    _staged,
    metric_rule,
    previewing as previewing,
    profiling as profiling,
)

pytestmark = pytest.mark.integration

GLUCOSE, SETPOINT = "Glucosee (mg/L)", "Temp SP (°C)"
CSV = f"Time (h),{GLUCOSE},{SETPOINT}\n0,1.5,37\n1,1.25,37\n".encode()
LAYOUT = document(["Time (h)", GLUCOSE, SETPOINT], [HOURS, value(), value()])
IGNORE = {"action": "ignore", "reason": "setpoint"}
STALE = "source_profile_rules_stale"


def glucose_rules() -> dict[str, dict]:
    """Return rules binding the misspelt glucose channel to glucose and ignoring the setpoint."""
    return {GLUCOSE: metric_rule("glucose", "mg/L"), SETPOINT: IGNORE}


def revision_channels(client, headers, profile_id, revision_id) -> dict:
    """Return the pinned channel rules a revision reads back."""
    response = client.get(
        f"/api/source-profiles/{profile_id}/revisions/{revision_id}", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["channels"]


def rules_upload(client, headers, revision_id: str):
    """Upload the rules file under a revision, on a new run."""
    return client.post(
        "/api/upload",
        data={"timezone": "UTC", "source_profile_revision_id": revision_id},
        files={"file": ("reader.csv", CSV, "text/csv")},
        headers=keyed(headers),
    )


def uploaded(client, headers, revision_id: str) -> str:
    """Upload the rules file under a revision and return its job id."""
    response = rules_upload(client, headers, revision_id)
    assert response.status_code == 202, response.text
    return response.json()["job_id"]


def _preview(client, headers, staged_id, channels):
    return client.post(
        f"/api/source-files/{staged_id}/preview",
        json={"layout_profile": LAYOUT, "timezone": "UTC", "channels": channels},
        headers=headers,
    )


def _counted(db: Session, source_id: UUID, layer: str) -> Counter:
    query = select(MeasurementRaw.column_name).where(MeasurementRaw.data_source_id == source_id)
    if layer != "raw":
        query = query.join(
            MeasurementNormalized, MeasurementNormalized.raw_measurement_id == MeasurementRaw.id
        )
    if layer == "curated":
        query = query.join(
            Measurement, Measurement.normalized_measurement_id == MeasurementNormalized.id
        )
    return Counter(db.scalars(query))


def source_state(job_id: str) -> dict:
    """Return a job's outcome and its source's mappings, row counts and mapping evidence."""
    with Session(engine) as db:
        job = db.get(IngestionJob, UUID(job_id))
        source_id = job.data_source_id
        metrics = {row.id: row.code for row in db.scalars(select(MeasurementType))}
        units = {row.id: row.symbol for row in db.scalars(select(Unit))}
        mappings = db.scalars(
            select(MetricMapping).where(MetricMapping.data_source_id == source_id)
        ).all()
        evidence = db.scalars(
            select(MeasurementNormalized.norm_metadata[EVIDENCE_KEY]).where(
                MeasurementNormalized.data_source_id == source_id
            )
        ).all()
        detail = job.error_detail or {}
        return {
            "job": (job.status, detail.get("code"), detail.get("rules")),
            "source_id": source_id,
            "run_id": str(db.get(DataSource, source_id).run_id),
            "mappings": {
                row.column_name: (
                    row.resolution_method,
                    metrics.get(row.measurement_type_id),
                    units.get(row.unit_id),
                    row.is_confirmed,
                    row.ignore_reason,
                )
                for row in mappings
            },
            "rows": {
                layer: _counted(db, source_id, layer) for layer in ("raw", "normalized", "curated")
            },
            "evidence": {
                (item["mapping_resolution_method"], item.get("source_profile_revision_id"))
                for item in evidence
            },
            "normalize": (job.step_details or {}).get("normalize", {}),
        }


def test_a_file_under_approved_rules_binds_every_channel_by_its_rule_and_ignores_the_setpoint(
    profiling, client
):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", CSV)
    preview = _preview(client, headers, staged_id, glucose_rules())
    assert preview.status_code == 200, preview.text
    series = {item["channel"]: item for item in preview.json()["series"]}
    profile_id, revision_id = _approved_revision(
        client, headers, staged_id, LAYOUT, channels=glucose_rules()
    )
    job_id = uploaded(client, headers, revision_id)
    _ingest()

    glucose = series[GLUCOSE]
    assert (glucose["binding"]["method"], glucose["binding"]["metric"]["code"]) == (
        "profile",
        "glucose",
    )
    assert (glucose["withheld"], glucose["ignore_reason"]) == (None, None)
    assert (series[SETPOINT]["binding"], series[SETPOINT]["ignore_reason"]) == (None, "setpoint")
    pinned = revision_channels(client, headers, profile_id, revision_id)
    assert pinned[SETPOINT] == IGNORE
    assert [len(pinned[GLUCOSE][part]) for part in ("metric_fingerprint", "unit_fingerprint")] == [
        64,
        64,
    ]
    source = source_state(job_id)
    assert source["job"] == ("completed", None, None)
    assert source["mappings"] == {
        GLUCOSE: ("profile", "glucose", "mg/L", False, None),
        SETPOINT: ("profile", None, None, False, "setpoint"),
    }
    assert source["rows"] == {
        "raw": Counter({GLUCOSE: 2, SETPOINT: 2}),
        "normalized": Counter({GLUCOSE: 2}),
        "curated": Counter({GLUCOSE: 2}),
    }
    assert source["evidence"] == {("profile", revision_id)}
    normalize = source["normalize"]
    assert (normalize["unresolved_columns"], normalize["ignored_columns"]) == (
        [],
        {SETPOINT: "setpoint"},
    )
    key = profiling.api_key()["X-Api-Key"]
    values, exclusions = run_data_admission(client, key, source["run_id"])
    assert ({name: len(rows) for name, rows in values.items()}, exclusions) == ({"glucose": 2}, [])


def test_a_preview_without_rules_resolves_as_before_and_the_digest_covers_the_rules(
    profiling, client
):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", CSV)

    plain = _preview(client, headers, staged_id, {}).json()
    ruled = _preview(client, headers, staged_id, glucose_rules()).json()
    ignored = _preview(client, headers, staged_id, {SETPOINT: IGNORE}).json()

    methods = {item["channel"]: (item["binding"] or {}).get("method") for item in plain["series"]}
    assert methods[GLUCOSE] == "fuzzy"
    assert len({plain["preview_digest"], ruled["preview_digest"], ignored["preview_digest"]}) == 3


def test_a_plain_reprocess_keeps_the_rules_the_source_was_read_under(profiling, client):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", CSV)
    profile_id, first = _approved_revision(
        client, headers, staged_id, LAYOUT, channels=glucose_rules()
    )
    job_id = uploaded(client, headers, first)
    _ingest()
    _approved_revision(
        client, headers, staged_id, LAYOUT, profile_id=profile_id, channels={SETPOINT: IGNORE}
    )
    read = source_state(job_id)

    reprocess = client.post(
        f"/api/ingestions/{read['source_id']}/reprocess", headers=keyed(headers)
    )
    assert reprocess.status_code == 202, reprocess.text
    _ingest()

    again = source_state(reprocess.json()["id"])
    assert again["job"] == ("completed", None, None)
    assert again["mappings"] == read["mappings"]
    assert again["evidence"] == {("profile", first)}


def test_a_stale_pin_stops_the_upload_preview_approval_and_job_and_names_the_rule(
    profiling, client, monkeypatch
):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", CSV)
    profile_id, revision_id = _approved_revision(
        client, headers, staged_id, LAYOUT, channels=glucose_rules()
    )
    pinned = revision_channels(client, headers, profile_id, revision_id)
    admitted = uploaded(client, headers, revision_id)
    copied = _propose(client, headers, staged_id, LAYOUT, name="Copied", channels=pinned)
    copied_id = copied.json()["result"]["id"]
    copied_revision = _profile(client, headers, copied_id)["revisions"][0]
    with Session(engine) as db:
        db.execute(
            update(MeasurementType)
            .where(MeasurementType.code == "glucose")
            .values(description="Glucose as the analyser reports it")
        )
        db.commit()
    rule = metric_rule("glucose", "mg/L")
    named = [{"channel": GLUCOSE, "metric_id": rule["metric_id"], "unit_id": rule["unit_id"],
              "stale": ["metric"]}]
    before = _row_counts(engine)

    at_admission = rules_upload(client, headers, revision_id)
    with monkeypatch.context() as patched:
        layout = parse_profile(json.dumps(LAYOUT))
        patched.setattr(upload_options, "approved_layout", lambda *_, **__: layout)
        in_command = rules_upload(client, headers, revision_id)
    shown = _preview(client, headers, staged_id, pinned).json()
    approval = _decide(
        client, headers, copied_id, copied_revision["id"],
        preview_digest=copied_revision["preview_digest"], source_file_id=staged_id,
    )
    _ingest(refusal="A channel rule pins a metric or unit the catalogue has changed")

    stale = {"code": STALE, "rules": named}
    assert [(row.status_code, row.json()["detail"]) for row in (at_admission, in_command)] == [
        (409, stale),
        (409, stale),
    ]
    assert _row_counts(engine) == before
    assert (shown["series"], shown["refusal"]["code"], shown["refusal"]["context"]) == (
        [],
        STALE,
        {"rules": named},
    )
    assert (approval.status_code, approval.json()["detail"]) == (409, stale)
    source = source_state(admitted)
    assert source["job"] == ("dead_letter", STALE, named)
    assert source["rows"]["normalized"] == Counter()
