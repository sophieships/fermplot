import pytest

from tests.proving_ground.generate import Truth
from tests.proving_ground.imports import Check
from tests.proving_ground.score import Attempt, grade


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [(3.127, "g/L", "finished"), (3.13, "g/L", "wrong number"), (3.125, "mg/L", "wrong number")],
)
def test_scientist_must_report_the_requested_quantity(value, unit, expected):
    truth = Truth.model_validate(
        dict(
            answers=[
                dict(vessel="V02", metric="Ethanol", unit="g/L", value=3.125, tolerance=0.002)
            ],
            left_out=[],
            readings={},
        )
    )
    attempt = Attempt.model_validate(
        dict(
            answers=[dict(vessel="V02", metric="Ethanol", unit=unit, value=value)],
            questions=["Which flask?"],
            stuck=None,
            screens=[],
            left_out=[],
        )
    )
    result = grade(truth, attempt, {})
    assert result["outcome"] == expected
    assert result["question_count"] == 1


def test_hidden_import_damage_takes_priority_over_incomplete_answers():
    truth = Truth.model_validate(
        dict(
            answers=[dict(vessel="V01", metric="Viability", unit="%", value=90, tolerance=0.01)],
            left_out=[],
            readings={"cells.csv": []},
        )
    )
    attempt = Attempt(
        answers=[], questions=[], screens=[], left_out=[], stuck="Cannot find viability"
    )
    assert grade(truth, attempt, {})["outcome"] == "stuck"
    imports = {"cells.csv": Check(status="silently wrong import", expected=1, missing=1)}
    result = grade(truth, attempt, imports)
    assert result["outcome"] == "silently wrong import"
    assert result["missing"] == ["V01 Viability"]


def test_a_correct_number_does_not_hide_an_unreported_omission():
    truth = Truth.model_validate(
        dict(
            answers=[dict(vessel="V01", metric="Ethanol", unit="g/L", value=1.2, tolerance=0.1)],
            left_out=[dict(file="draws.csv", at="5", reason="missing time")],
            readings={"draws.csv": []},
        )
    )
    attempt = Attempt.model_validate(
        dict(
            answers=[dict(vessel="V01", metric="Ethanol", unit="g/L", value=1.3)],
            questions=[],
            screens=[],
            left_out=[],
            stuck=None,
        )
    )
    imports = {"draws.csv": Check(status="read", expected=2, read=2)}
    assert grade(truth, attempt, imports)["outcome"] == "stuck"
    attempt.left_out = truth.left_out
    assert grade(truth, attempt, imports)["outcome"] == "finished"
