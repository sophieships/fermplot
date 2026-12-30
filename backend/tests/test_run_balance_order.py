"""Sample order and balance evidence from published runs."""

import pytest

from app.services.balance.evaluator import retain_balance_result
from tests.balance_response_fixtures import (
    _assays,
    _feed,
    _formation,
    _inoculate,
    _prepared,
    _write,
)
from tests.balance_response_fixtures import jobs_lab as jobs_lab
from tests.retained_balance_fixtures import _activate, _probe
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture

pytestmark = pytest.mark.integration

BEFORE = "reading_before_sample"


def _choices(prepared):
    return [c.value for c in prepared.context.choices if c.key == "sample_order"]


def test_coincident_draws_and_additions_record_the_default_order(lab):
    _probe(lab, readings="0,2\n3,2\n")
    _assays(lab, "A,1,0.1,1\nB,2,0.1,5\n", "glucose", draw=True)
    _inoculate(lab)
    _write(
        lab,
        "POST",
        f"/solutions/{_feed(lab)}/additions",
        201,
        time_hours=1,
        amount=0.005,
        unit="L",
    )
    spec = _formation(lab, "glucose")
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 3
    prepared = _prepared(lab, spec, _activate(lab))
    result = retain_balance_result(prepared.result)
    assert result.value == pytest.approx(6.1)
    assert result.sample_order_assumption == {
        "coincident_sample_times": 2,
        "coincident_addition_times": 1,
        "rule_id": "sample_order_default",
        "rule_version": 1,
    }
    assert _choices(prepared) == [BEFORE]
