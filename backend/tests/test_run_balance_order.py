"""Sample order and balance evidence from published runs."""

from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.database import SessionLocal
from app.models.domain import AssayResult, Measurement, MeasurementType, Sample
from app.services.reactor_balance import species_balances
from app.services.reactor_record import ReactorRecord, Series
from app.services.run_balance_inputs import apply_run_facts, load_run_facts
from tests.channel_rules_fixtures import apply, source_state, uploaded
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, document, value
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _approved_revision, _ingest, _promote, _staged, metric_rule
from tests.upload_fixtures import previewing as previewing
from tests.upload_fixtures import profiling as profiling

pytestmark = pytest.mark.integration

VOLUME_HEADER = "Vessel Volume (L)"
VOLUME_LAYOUT = document(["Hours", VOLUME_HEADER], [HOURS, value()])
ASSAY_LAYOUT = document(
    ["Hours", "Sample", "Draw", "Glucose"],
    [HOURS, SAMPLE_CODE, {"role": "sample_volume", "unit": "L"}, analyte("glucose", "g/L")],
    target="samples",
    units="none",
)
ASSAYS = b"Hours,Sample,Draw,Glucose\n0,A,0.1,1\n10,B,0.06,3\n10,C,0.04,3\n20,D,0.1,5\n"
AFTER = "reading_after_sample"
BEFORE = "reading_before_sample"


@pytest.fixture
def publish(client, profiling):
    def run(volumes, *, times=(0, 10, 20), **fields):
        headers = profiling.session()
        csv = (
            "Hours,"
            + VOLUME_HEADER
            + "\n"
            + "".join(f"{hour},{litres}\n" for hour, litres in zip(times, volumes, strict=True))
        ).encode()
        staged = _staged(client, headers, "vessel.csv", csv)
        rules = {VOLUME_HEADER: metric_rule("vessel_volume", "L")}
        profile_id, revision_id = _approved_revision(
            client, headers, staged, VOLUME_LAYOUT, channels=rules, **fields
        )
        job = uploaded(client, headers, revision_id, csv)
        _ingest()
        state = source_state(job)
        assert state["job"] == ("completed", None, None)
        run_id = state["run_id"]

        assays = _staged(client, headers, "draws.csv", ASSAYS)
        _, assay_revision = _approved_revision(
            client, headers, assays, ASSAY_LAYOUT, name="Assay worksheet", sample_order=AFTER
        )
        response = _promote(
            client,
            headers,
            assays,
            run_id,
            file_kind="assay",
            source_profile_revision_id=assay_revision,
        )
        assert response.status_code == 202, response.text
        _ingest()

        with SessionLocal() as db:
            metric = db.scalar(
                select(MeasurementType.id).where(MeasurementType.code == "vessel_volume")
            )
        declared = client.put(
            f"/api/runs/{run_id}/volume-source",
            json={"source": "measured", "metric_id": str(metric), "reading": "ungassed_volume"},
            headers=keyed(profiling.api_key()),
        )
        assert declared.status_code == 200, declared.text
        return UUID(run_id), metric, state["source_id"], staged, profile_id, revision_id, rules

    return run


def _balance(run_id, metric_id):
    with SessionLocal() as db:
        volumes = db.execute(
            select(Measurement.time_hours, Measurement.value_numeric)
            .where(Measurement.run_id == run_id, Measurement.measurement_type_id == metric_id)
            .order_by(Measurement.time_hours)
        ).all()
        assays = {
            time: concentration
            for time, concentration in db.execute(
                select(Sample.sample_time_hours, AssayResult.canonical_value_numeric)
                .join(AssayResult, AssayResult.sample_id == Sample.id)
                .where(Sample.run_id == run_id)
                .order_by(Sample.sample_time_hours)
            )
            if time is not None and concentration is not None
        }
        record = apply_run_facts(
            ReactorRecord(
                volume=None,
                concentrations_g_per_l={"glucose": Series(*zip(*assays.items(), strict=True))},
            ),
            load_run_facts(db, run_id),
            {metric_id: Series(*zip(*volumes, strict=True))},
            assay_origins={},
            max_bracket_gap_hours=22,
        )
    assert isinstance(record, ReactorRecord), record
    balances = species_balances(record, ["glucose"], 0, 20, max_bracket_gap_hours=22)
    assert isinstance(balances, dict), balances
    return balances["glucose"], record.sample_order_assumption


@pytest.mark.core
@pytest.mark.parametrize(
    ("order", "volumes", "terms"),
    [
        (None, (2, 1.9, 1.8), (2, 9, 0.4)),
        (BEFORE, (2, 1.9, 1.8), (2, 9, 0.4)),
        (AFTER, (1.9, 1.8, 1.7), (1.9, 8.5, 0.8)),
    ],
    ids=["assumed", "declared-before", "declared-after"],
)
def test_balance_reads_sample_order_from_the_volume_profile(publish, order, volumes, terms):
    run_id, metric, *_ = publish(volumes, **({"sample_order": order} if order else {}))
    result, note = _balance(run_id, metric)
    assert (result.start_amount_g, result.end_amount_g, result.withdrawn_g) == pytest.approx(terms)
    assert result.net_formation_g == pytest.approx(7.4)
    if order is None:
        assert note == {
            "coincident_sample_times": 3,
            "rule_id": "sample_order_default",
            "rule_version": 1,
        }
    else:
        assert note is None


def test_no_assumption_note_when_no_sample_time_coincides_with_a_volume_reading(publish):
    run_id, metric, *_ = publish((2, 1.9, 1.8), times=(-1, 9, 21))
    _, note = _balance(run_id, metric)
    assert note is None


def test_reprocessing_adopts_the_new_volume_profile_order(publish, client, profiling):
    run_id, metric, source_id, staged, profile_id, _, rules = publish((2, 1.9, 1.8))
    before, _ = _balance(run_id, metric)
    headers = profiling.session()
    _, revision = _approved_revision(
        client,
        headers,
        staged,
        VOLUME_LAYOUT,
        profile_id=profile_id,
        channels=rules,
        sample_order=AFTER,
    )
    fetched = client.get(f"/api/source-profiles/{profile_id}/revisions/{revision}", headers=headers)
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["sample_order"] == AFTER
    queued = apply(client, headers, source_id, revision)
    assert queued.status_code == 202, queued.text

    pending, note = _balance(run_id, metric)
    assert pending.net_formation_g == before.net_formation_g
    assert note is not None

    _ingest()
    assert source_state(queued.json()["id"])["job"] == ("completed", None, None)
    after, note = _balance(run_id, metric)
    assert after.net_formation_g == pytest.approx(7.8)
    assert after.withdrawn_g == pytest.approx(0.8)
    assert note is None
