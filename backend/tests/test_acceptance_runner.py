"""Tests for the checked-in local acceptance coverage contract."""

from scripts.run_acceptance import _acceptance_profile_errors


def test_acceptance_profile_accepts_exact_parameterized_cases():
    profile = {
        "schema_version": 2,
        "requirements": [
            {
                "requirement": "parameterized contract",
                "node_ids": [
                    "tests/test_example.py::test_contract[first]",
                    "tests/test_example.py::test_contract[second]",
                    "tests/test_example.py::test_single",
                ],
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
        "schema_version": 2,
        "requirements": [
            {
                "requirement": "required contract",
                "node_ids": [
                    "tests/test_example.py::test_required[first]",
                    "tests/test_example.py::test_required[second]",
                ],
            }
        ],
    }

    errors = _acceptance_profile_errors(
        ["tests/test_example.py::test_untracked"],
        profile,
    )

    assert errors == [
        "missing checked-in cases: "
        "tests/test_example.py::test_required[first], "
        "tests/test_example.py::test_required[second]",
        "unexpected marked cases: tests/test_example.py::test_untracked",
    ]
