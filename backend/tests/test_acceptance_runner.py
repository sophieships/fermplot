"""Tests for the checked-in local acceptance coverage contract."""

import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from scripts import run_acceptance as runner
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
        (
            "missing checked-in cases: "
            "tests/test_example.py::test_required[first], "
            "tests/test_example.py::test_required[second]"
        ),
        "unexpected marked cases: tests/test_example.py::test_untracked",
    ]


@pytest.mark.parametrize("fail_pass", [False, True])
def test_acceptance_holds_ownership_through_failure_cleanup(monkeypatch, fail_pass):
    held = []
    cleaned = []

    @contextmanager
    def own(config):
        held.append(config)
        try:
            yield
        finally:
            held.pop()

    def run_pass(*args, **kwargs):
        assert held
        if fail_pass:
            raise runner.AcceptanceFailure("failed pass")

    def cleanup(config, environment):
        assert held == [config]
        cleaned.append(config)

    monkeypatch.setenv(
        "TEST_DATABASE_URL", "postgresql+psycopg://app:app@localhost:5532/fermplot_test"
    )
    monkeypatch.setenv(
        "TEST_MIGRATION_DATABASE_URL",
        "postgresql+psycopg://owner:owner@localhost:5532/fermplot_test",
    )
    monkeypatch.setattr(runner.shutil, "which", lambda _: "/usr/bin/true")
    monkeypatch.setattr(runner, "own_test_database", own)
    monkeypatch.setattr(runner, "_validate_backend_profile", lambda _: None)
    monkeypatch.setattr(runner, "_run_acceptance_pass", run_pass)
    monkeypatch.setattr(runner, "_prepare_database", cleanup)
    assert runner.main() == int(fail_pass)
    assert len(cleaned) == 1 and held == []


@pytest.mark.parametrize(
    ("reported", "error"),
    [
        ({"auth.test.ts": ["passed"], "compare.test.ts": ["passed"]}, None),
        ({"auth.test.ts": ["passed"]}, "missing checked-in files: .*compare.test.ts"),
        (
            {
                "auth.test.ts": ["passed"],
                "compare.test.ts": ["passed"],
                "extra.test.ts": ["passed"],
            },
            "unexpected files: .*extra.test.ts",
        ),
        (
            {"auth.test.ts": ["passed"], "compare.test.ts": []},
            "no executed passing cases: .*compare.test.ts",
        ),
        (
            {"auth.test.ts": ["passed"], "compare.test.ts": ["pending"]},
            "no executed passing cases: .*compare.test.ts",
        ),
    ],
)
def test_frontend_acceptance_requires_every_intended_file_to_execute(
    tmp_path, monkeypatch, reported, error
):
    monkeypatch.setattr(runner, "FRONTEND_ROOT", tmp_path)
    monkeypatch.setattr(runner, "FRONTEND_TESTS", ("auth.test.ts", "compare.test.ts"))
    for name in runner.FRONTEND_TESTS:
        (tmp_path / name).touch()

    def run(command, **kwargs):
        report = next(arg.split("=", 1)[1] for arg in command if arg.startswith("--outputFile="))
        Path(report).write_text(
            json.dumps(
                {
                    "testResults": [
                        {
                            "name": str(tmp_path / name),
                            "assertionResults": [{"status": status} for status in statuses],
                        }
                        for name, statuses in reported.items()
                    ],
                }
            )
        )

    monkeypatch.setattr(runner, "_run", run)
    if error:
        with pytest.raises(runner.AcceptanceFailure, match=error):
            runner._run_frontend_acceptance("bun", {})
    else:
        runner._run_frontend_acceptance("bun", {})


def test_frontend_acceptance_rejects_a_missing_file_before_running(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "FRONTEND_ROOT", tmp_path)
    monkeypatch.setattr(runner, "FRONTEND_TESTS", ("compare.test.ts",))
    monkeypatch.setattr(
        runner, "_run", lambda *args, **kwargs: pytest.fail("must not run missing files")
    )

    with pytest.raises(
        runner.AcceptanceFailure, match="Missing frontend acceptance files: .*compare.test.ts"
    ):
        runner._run_frontend_acceptance("bun", {})
