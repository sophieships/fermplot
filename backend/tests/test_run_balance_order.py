"""Sample order and balance evidence from published runs."""

import pytest

from tests.balance_response_fixtures import _author_version, _prepare_version, balance_spec
from tests.channel_rules_fixtures import apply
from tests.layout_profile_fixtures import HOURS, SAMPLE_CODE, analyte, document
from tests.retained_balance_fixtures import _activate, _ingested, _probe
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


def test_no_assumption_note_when_no_sample_time_coincides_with_a_volume_reading(lab, publish):
    version, plan, _ = publish((2, 1.9, 1.8), times=(-1, 9, 21))
    result = _prepare_version(lab, version, plan).result
    assert result.outcome == "value"
    assert result.sample_order_assumption is None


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
