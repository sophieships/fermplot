"""Sample order and balance evidence from published runs."""

from uuid import UUID

import pytest

from app.services.balance.evaluator import retain_balance_result
from tests.balance_response_fixtures import (
    _assays,
    _author_version,
    _define,
    _feed,
    _formation,
    _inoculate,
    _prepare_version,
    _prepared,
    _write,
    balance_spec,
)
from tests.balance_response_fixtures import jobs_lab as jobs_lab
from tests.channel_rules_fixtures import apply
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, document
from tests.retained_balance_fixtures import _activate, _ingested, _online, _probe
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.unit_resolution_support import keyed
from tests.upload_fixtures import _approved_revision, _promote, _staged

pytestmark = pytest.mark.integration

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
def publish(lab):
    def run(volumes, *, times=(0, 10, 20), **fields):
        readings = "".join(
            f"{hour},{liters}\n" for hour, liters in zip(times, volumes, strict=True)
        )
        source = _probe(lab, readings=readings, **fields)
        assays = _staged(lab.client, {}, "draws.csv", ASSAYS)
        _, revision = _approved_revision(
            lab.client, {}, assays, ASSAY_LAYOUT, name="Assay worksheet", sample_order=AFTER
        )
        uploaded = _promote(
            lab.client,
            {},
            assays,
            str(lab.run),
            file_kind="assay",
            source_profile_revision_id=revision,
        )
        assert uploaded.status_code == 202, uploaded.text
        _ingested(lab, uploaded.json()["job_id"])
        inoculated = lab.client.post(
            lab.url + "/events",
            headers=keyed({}),
            json={"event_type": "inoculation", "event_ts_utc": "2026-01-01T00:00:00Z"},
        )
        assert inoculated.status_code == 201, inoculated.text
        spec = balance_spec("net_formation:v1", concentration=lab.metrics["glucose"][0])
        spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 22
        return _author_version(lab, spec), _activate(lab), source

    return run


@pytest.mark.reference
@pytest.mark.parametrize(
    ("order", "volumes"),
    [
        (None, (2, 1.9, 1.8)),
        (BEFORE, (2, 1.9, 1.8)),
        (AFTER, (1.9, 1.8, 1.7)),
    ],
    ids=["assumed", "declared-before", "declared-after"],
)
def test_balance_reads_sample_order_from_the_volume_profile(lab, publish, order, volumes):
    version, plan, _ = publish(volumes, **({"sample_order": order} if order else {}))
    result = _prepare_version(lab, version, plan).result
    assert result.value == pytest.approx(7.4)
    if order is None:
        assert result.sample_order_assumption == {
            "coincident_sample_times": 3,
            "rule_id": "sample_order_default",
            "rule_version": 1,
        }
    else:
        assert result.sample_order_assumption is None


@pytest.mark.reference
@pytest.mark.parametrize(("order", "expected"), [(None, 8.1), (BEFORE, 8.1), (AFTER, 8.5)])
def test_assay_draws_between_volume_readings_retain_default_order(lab, order, expected):
    _probe(lab, readings="0,2\n3,2\n", **({"sample_order": order} if order else {}))
    _assays(lab, "A,1,0.1,1\nB,2,0.1,5\n", "glucose", draw=True)
    _inoculate(lab)
    spec = _formation(lab, "glucose")
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 3
    prepared = _prepared(lab, spec, _activate(lab))
    result = retain_balance_result(prepared.result)
    assert result.value == pytest.approx(expected)
    choices = [c.value for c in prepared.context.choices if c.key == "sample_order"]
    if order is None:
        assert result.sample_order_assumption == {
            "coincident_sample_times": 2,
            "rule_id": "sample_order_default",
            "rule_version": 1,
        }
        assert choices == [BEFORE]
    else:
        assert result.sample_order_assumption is None
        assert choices == []


@pytest.mark.reference
@pytest.mark.parametrize(("hour", "expected"), [(1, 6), (1.5, 6), (2, 8)])
def test_only_boundary_additions_require_an_assumed_order(lab, hour, expected):
    _probe(lab, readings="0,2\n3,2\n")
    _assays(lab, "A,1,1\nB,2,5\n", "glucose")
    _inoculate(lab)
    _write(
        lab,
        "POST",
        f"/solutions/{_feed(lab)}/additions",
        201,
        time_hours=hour,
        amount=0.005,
        unit="L",
    )
    prepared = _prepared(lab, _formation(lab, "glucose"), _activate(lab))
    result = retain_balance_result(prepared.result)
    assert result.value == pytest.approx(expected)
    choices = [c.value for c in prepared.context.choices if c.key == "sample_order"]
    if hour == 1.5:
        assert result.sample_order_assumption is None
        assert choices == []
    else:
        assert result.sample_order_assumption == {
            "coincident_sample_times": 0,
            "coincident_addition_times": 1,
            "rule_id": "sample_order_default",
            "rule_version": 1,
        }
        assert choices == [BEFORE]


@pytest.mark.reference
@pytest.mark.parametrize(
    ("middle", "hour", "order", "fitted", "assumed"),
    [
        (1, 1, None, 9 / 14, True),
        (1, 1, AFTER, 5 / 7, False),
        (1, 2, None, 9 / 14, False),
        (1.5, 1.5, None, 2 / 3, False),
    ],
    ids=["default", "declared-after", "between-readings", "zero-weight"],
)
def test_specific_rates_retain_order_only_for_an_influential_addition(
    jobs_lab, middle, hour, order, fitted, assumed
):
    lab = jobs_lab
    _probe(lab, readings="0,1\n3,1\n", **({"sample_order": order} if order else {}))
    _online(
        lab,
        "concentrations.csv",
        f"0,1,1\n{middle},2,1\n3,4,1\n",
        {"Glucose": ("glucose", "g/L"), "Biomass": ("dry_cell_weight", "g/L")},
    )
    _write(
        lab,
        "POST",
        f"/solutions/{_feed(lab)}/additions",
        201,
        time_hours=hour,
        amount=0.0025,
        unit="L",
    )

    def rate(method):
        spec = balance_spec(
            method, species=lab.metrics["glucose"][0], biomass=lab.metrics["dry_cell_weight"][0]
        )
        for given in spec["inputs"].values():
            given["source_kind"] = "measurements"
        spec["calculation"]["parameters"].update(direction="formation", max_bracket_gap_hours=3)
        return spec

    definitions = _define(lab, Fitted=rate("specific_rate:v1"), Mean=rate("mean_specific_rate:v1"))
    plan = _activate(lab)
    for label, expected in [("Fitted", fitted), ("Mean", 2 / 3)]:
        version = UUID(definitions[label]["active_spec"]["id"])
        prepared = _prepare_version(lab, version, plan)
        result = retain_balance_result(prepared.result)
        assert result.value == pytest.approx(expected)
        choices = [c.value for c in prepared.context.choices if c.key == "sample_order"]
        if assumed and label == "Fitted":
            assert result.sample_order_assumption == {
                "coincident_sample_times": 0,
                "coincident_addition_times": 1,
                "rule_id": "sample_order_default",
                "rule_version": 1,
            }
            assert choices == [BEFORE]
        else:
            assert result.sample_order_assumption is None
            assert choices == []


def test_reprocessing_adopts_the_new_volume_profile_order(lab, publish):
    version, plan, (source, profile_id, layout, rules) = publish((2, 1.9, 1.8))
    before = _prepare_version(lab, version, plan).result
    staged = _staged(
        lab.client, {}, "after.csv", b"Time (h),Vessel Volume (L)\n0,2\n10,1.9\n20,1.81\n"
    )
    _, revision = _approved_revision(
        lab.client, {}, staged, layout, profile_id=profile_id, channels=rules, sample_order=AFTER
    )
    queued = apply(lab.client, {}, source, revision)
    assert queued.status_code == 202, queued.text

    pending = _prepare_version(lab, version, plan).result
    assert pending.value == before.value == pytest.approx(7.4)
    assert pending.sample_order_assumption is not None

    _ingested(lab, queued.json()["id"])
    after = _prepare_version(lab, version, plan).result
    assert after.value == pytest.approx(7.8)
    assert after.sample_order_assumption is None
