"""Tests for the checked-in local acceptance coverage contract."""

from scripts.run_acceptance import _acceptance_profile_errors


def test_acceptance_profile_accepts_exact_parameterized_cases():
    profile = {
        "schema_version": 1,
        "expected_total_cases": 3,
        "requirements": [
            {
                "requirement": "parameterized contract",
                "node_id": "tests/test_example.py::test_contract",
                "expected_cases": 2,
            },
            {
                "requirement": "single contract",
                "node_id": "tests/test_example.py::test_single",
                "expected_cases": 1,
            },
        ],
    }

    errors = _acceptance_profile_errors(
        [
            "tests/test_example.py::test_contract[first]",
            "tests/test_example.py::test_contract[second]",
            "tests/test_example.py::test_single",
        ],
        profile,
    )

    assert errors == []


def test_acceptance_profile_rejects_missing_and_unexpected_cases():
    profile = {
        "schema_version": 1,
        "expected_total_cases": 2,
        "requirements": [
            {
                "requirement": "required contract",
                "node_id": "tests/test_example.py::test_required",
                "expected_cases": 2,
            }
        ],
    }

    errors = _acceptance_profile_errors(
        ["tests/test_example.py::test_untracked"],
        profile,
    )

    assert errors == [
        "'required contract' expected 2 case(s), collected 0",
        "unexpected marked cases: tests/test_example.py::test_untracked",
        "expected 2 total case(s), collected 1",
    ]
