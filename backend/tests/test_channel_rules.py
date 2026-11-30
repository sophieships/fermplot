"""Channel rules in a source profile revision, applied at preview and normalisation (#2042)."""

from collections import Counter
from fractions import Fraction
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.database import engine
from app.models.domain import (
    IngestionJob,
    MeasurementChannel,
    MeasurementType,
    Unit,
    UnitAlias,
)
from tests.channel_rules_fixtures import (
    CSV,
    GLUCOSE,
    IGNORE,
    LAYOUT,
    SETPOINT,
    STALE,
    apply,
    glucose_rules,
    pins,
    revision_channels,
    rules_upload,
    source_state,
    uploaded,
)
from tests.layout_profile_fixtures import HOURS, document, value
from tests.unit_resolution_support import keyed, mapping_for, normalized_rows, run_data_admission
from tests.upload_fixtures import (
    _approved_revision,
    _decide,
    _ingest,
    _profile,
    _propose,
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

pytestmark = pytest.mark.integration

TEMP = "Temp"
TEMP_LAYOUT = document(["Time (h)", TEMP], [HOURS, value()], units="row_below_header")


def _preview(client, headers, staged_id, channels, layout=LAYOUT):
    return client.post(
        f"/api/source-files/{staged_id}/preview",
        json={"layout_profile": layout, "timezone": "UTC", "channels": channels},
        headers=headers,
    )


def _temperatures(unit: str, reading: float) -> bytes:
    return f"Time (h),{TEMP}\nh,{unit}\n0,{reading}\n1,{reading}\n".encode()


def _celsius_rules() -> dict[str, dict]:
    return {TEMP: metric_rule("temperature", "C")}


def _celsius_revision(client, headers) -> tuple[str, str]:
    """Add kelvin to the catalogue, then approve a profile binding the temperature to °C."""
    with Session(engine) as db:
        celsius = db.scalars(select(Unit).where(Unit.symbol == "C")).one()
        kelvin = Unit(symbol="K", name="kelvin", unit_type="temperature", base_unit_id=celsius.id)
        kelvin.set_conversion_factor(Fraction(1))
        kelvin.set_conversion_offset(Fraction(-27315, 100))
        db.add(kelvin)
        db.commit()
    staged_id = _staged(client, headers, "reactor.csv", _temperatures("C", 37))
    return _approved_revision(client, headers, staged_id, TEMP_LAYOUT, channels=_celsius_rules())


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
    assert mapping_for(source["run_id"], GLUCOSE).unit_origin == "profile"
    assert mapping_for(source["run_id"], SETPOINT).unit_origin is None
    assert [
        row.norm_metadata["scientific_unit_evidence"]["unit_origin"]
        for row in normalized_rows(source["run_id"], GLUCOSE)
    ] == ["profile", "profile"]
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


def test_a_proposal_key_reused_with_other_rules_is_refused_and_proposes_nothing(profiling, client):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reader.csv", CSV)
    key = str(uuid4())

    def propose(channels):
        body = {"name": "Plate reader", "source_file_id": staged_id, "timezone": "UTC"}
        return client.post(
            "/api/source-profiles",
            json={**body, "layout": LAYOUT, "channels": channels},
            headers=keyed(headers, key),
        )

    assert propose(glucose_rules()).status_code == 201
    reused = propose({SETPOINT: IGNORE})

    assert (reused.status_code, reused.json()["detail"]) == (
        409,
        {"code": "idempotency_key_mismatch"},
    )
    assert len(client.get("/api/source-profiles", headers=headers).json()["items"]) == 1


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
    profiling, client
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
    named = [
        {
            "channel": GLUCOSE,
            "metric_id": rule["metric_id"],
            "unit_id": rule["unit_id"],
            "stale": ["metric"],
        }
    ]
    before = _row_counts(engine)

    refused = rules_upload(client, headers, revision_id)
    shown = _preview(client, headers, staged_id, pinned).json()
    approval = _decide(
        client,
        headers,
        copied_id,
        copied_revision["id"],
        preview_digest=copied_revision["preview_digest"],
        source_file_id=staged_id,
    )
    _ingest(refusal="A channel rule pins a metric or unit the catalog has changed")

    stale = {"code": STALE, "rules": named}
    assert (refused.status_code, refused.json()["detail"]) == (409, stale)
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


def test_a_unit_the_reader_cuts_binds_no_unit_and_its_readings_are_withheld_without_a_rule(
    profiling, client
):
    headers = profiling.session()
    kelvin = _temperatures(f"{CUT}K", 310.15)
    staged_id = _staged(client, headers, "kelvin.csv", kelvin)
    _, revision_id = _approved_revision(client, headers, staged_id, TEMP_LAYOUT)

    (series,) = _preview(client, headers, staged_id, {}, TEMP_LAYOUT).json()["series"]
    job_id = uploaded(client, headers, revision_id, kelvin)
    _ingest()

    source = source_state(job_id)
    data = client.get(
        f"/api/runs/{source['run_id']}/data?series_representation=acquisition-v1",
        headers=profiling.api_key(),
    ).json()
    warnings = {warning["code"]: warning.get("detail") for warning in data["warnings"]}
    binding = series["binding"]
    assert (binding["metric"]["code"], binding["unit_resolution"], binding["unit"]) == (
        "temperature",
        "explicit_unresolved",
        None,
    )
    assert source["mappings"] == {TEMP: ("exact", "temperature", None, False, None)}
    assert (source["rows"]["normalized"], source["rows"]["curated"]) == (
        Counter({TEMP: 2}),
        Counter(),
    )
    assert (data["variables"], warnings.get("unit_unresolved")) == (
        [],
        [{"column_name": TEMP, "unit_symbol": CUT, "row_count": 2, "reason": "unresolved"}],
    )


UNKNOWN = "is not in the unit catalog, so it cannot be matched to 'C'"
CUT = "C" + " " * 49


def _bound(preview: dict) -> list[tuple[str, str | None, str, str, str | None]]:
    return [
        (
            row["channel"],
            row["unit_symbol"],
            row["binding"]["metric"]["code"],
            row["binding"]["unit"]["symbol"],
            row["withheld"],
        )
        for row in preview["series"]
    ]


@pytest.mark.parametrize(
    ("unit", "shown", "listed", "rule"),
    [
        ("K", "K", "K", "differs from 'C'"),
        ("degK", "degK", "degK", UNKNOWN),
        (f"{CUT}K", CUT, None, UNKNOWN),
    ],
)
def test_a_file_stating_a_unit_other_than_its_rules_is_refused_and_stores_nothing(
    profiling, client, unit, shown, listed, rule
):
    headers = profiling.session()
    _, revision_id = _celsius_revision(client, headers)
    kelvin = _temperatures(unit, 310.15)
    staged_id = _staged(client, headers, "kelvin.csv", kelvin)

    preview = _preview(client, headers, staged_id, _celsius_rules(), TEMP_LAYOUT).json()
    job_id = uploaded(client, headers, revision_id, kelvin)
    _ingest(refusal="the unit its channel rule declares for temperature")

    message = (
        f"Column 'Temp': unit '{shown}' {rule}, the unit its channel rule declares for temperature."
    )
    job = client.get(f"/api/ingestions/{job_id}", headers=headers).json()
    source = source_state(job_id)
    with Session(engine) as db:
        detail = db.get_one(IngestionJob, UUID(job_id)).error_detail
        channels = db.scalar(
            select(func.count())
            .select_from(MeasurementChannel)
            .where(MeasurementChannel.data_source_id == source["source_id"])
        )
    assert (_bound(preview), preview["refusal"]["code"], preview["refusal"]["message"]) == (
        [(TEMP, listed, "temperature", "C", "layout_unit_conflict")],
        "layout_unit_conflict",
        message,
    )
    assert (job["status"], job["error_code"], job["safe_error_message"]) == (
        "dead_letter",
        "layout_unit_conflict",
        message,
    )
    assert (detail["column"], detail["value"], detail["declared_unit"]) == (TEMP, shown, "C")
    assert source["mappings"] == {}
    assert source["rows"] == {layer: Counter() for layer in ("raw", "normalized", "curated")}
    assert channels == 0


@pytest.mark.parametrize(("unit", "reported_unit"), [("°C", "°C"), ("", None)])
def test_a_file_stating_its_rules_unit_or_no_unit_is_read_by_the_rule(
    profiling, client, unit, reported_unit
):
    headers = profiling.session()
    _, revision_id = _celsius_revision(client, headers)

    job_id = uploaded(client, headers, revision_id, _temperatures(unit, 37))
    _ingest()

    source = source_state(job_id)
    assert source["job"] == ("completed", None, None)
    assert source["mappings"] == {TEMP: ("profile", "temperature", "C", False, None)}
    assert source["rows"]["curated"] == Counter({TEMP: 2})
    response = client.get(
        f"/api/data-sources/{source['source_id']}/metric-mappings", headers=headers
    )
    assert response.status_code == 200, response.text
    (mapping,) = response.json()["mappings"]
    assert mapping["unit_symbol_raw"] == reported_unit
    context = mapping["source_data_context"]
    assert context["unit_raw_values"] == ["C"]
    assert [sample["unit_raw"] for sample in context["sample_values"]] == ["C", "C"]


def test_a_next_revision_rebinds_a_channel_whose_unit_its_profile_rule_contradicts(
    profiling, client
):
    headers = profiling.session()
    profile_id, _ = _celsius_revision(client, headers)
    kelvin = _temperatures("K", 310.15)
    staged_id = _staged(client, headers, "kelvin.csv", kelvin)

    _, revision_id = _approved_revision(
        client,
        headers,
        staged_id,
        TEMP_LAYOUT,
        profile_id=profile_id,
        channels={TEMP: metric_rule("temperature", "K")},
    )
    job_id = uploaded(client, headers, revision_id, kelvin)
    _ingest()

    source = source_state(job_id)
    assert source["job"] == ("completed", None, None)
    assert source["mappings"] == {TEMP: ("profile", "temperature", "K", False, None)}


def test_reprocess_keeps_a_confirmed_celsius_mapping_under_a_new_kelvin_rule(profiling, client):
    headers = profiling.session()
    profile_id, first = _celsius_revision(client, headers)
    job_id = uploaded(client, headers, first, _temperatures("C", 37))
    _ingest()
    source_id = source_state(job_id)["source_id"]
    response = client.get(f"/api/data-sources/{source_id}/metric-mappings", headers=headers)
    assert response.status_code == 200, response.text
    (mapping,) = response.json()["mappings"]
    confirmed = client.post(f"/api/metric-mappings/{mapping['id']}/confirm", headers=keyed(headers))
    assert confirmed.status_code == 200, confirmed.text

    staged_id = _staged(client, headers, "kelvin.csv", _temperatures("K", 310.15))
    _, second = _approved_revision(
        client,
        headers,
        staged_id,
        TEMP_LAYOUT,
        profile_id=profile_id,
        channels={TEMP: metric_rule("temperature", "K")},
    )
    applied = apply(client, headers, source_id, second)
    assert applied.status_code == 202, applied.text
    _ingest()

    source = source_state(applied.json()["id"])
    assert pins(source_id) == (first, second, 2)
    assert source["job"] == ("completed", None, None)
    assert source["mappings"] == {TEMP: ("profile", "temperature", "C", True, None)}
    assert source["rows"]["curated"] == Counter({TEMP: 2})


def test_a_refused_preview_never_approves_once_the_catalogue_admits_the_unit(profiling, client):
    headers = profiling.session()
    staged_id = _staged(client, headers, "reactor.csv", _temperatures("centigrade", 37))
    created = _propose(client, headers, staged_id, TEMP_LAYOUT, channels=_celsius_rules())
    assert created.status_code == 201, created.text
    profile_id = created.json()["result"]["id"]
    revision = _profile(client, headers, profile_id)["revisions"][0]
    with Session(engine) as db:
        celsius = db.scalars(select(Unit).where(Unit.symbol == "C")).one()
        db.add(UnitAlias(unit_id=celsius.id, alias="centigrade"))
        db.commit()

    approved = _decide(
        client,
        headers,
        profile_id,
        revision["id"],
        preview_digest=revision["preview_digest"],
        source_file_id=staged_id,
    )

    assert (approved.status_code, approved.json()["detail"]["code"]) == (
        409,
        "preview_digest_mismatch",
    )
