"""Ingestion retry: its attempts and backoff, and the registry's coverage of every code it can raise."""

from __future__ import annotations

import ast
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from app.core import attempt_policies
from app.core.attempt_policies import (
    DEFAULT_POLICY,
    FAILURE_POLICIES,
    UNCLASSIFIED_FAILURE_CODE,
    RetryPolicy,
    policy_for,
)
from app.services.ingestion_failure_messages import (
    GENERIC_FAILURE_MESSAGE,
    safe_failure_message,
)
from app.services.upload_destination import UploadDestinationError
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.db_doubles import OwnedSourceLeaseDB

_APP = Path(__file__).resolve().parents[1] / "app"

# Every module that can put a code on `IngestionJob.error_detail`.
_CODE_SOURCES = (
    "core/ambr/catalog.py",
    "core/ambr/history.py",
    "core/ambr/options.py",
    "core/ambr/package.py",
    "core/ambr/producer.py",
    "core/ambr/refusal.py",
    "core/csv_processor.py",
    "core/duplicate_timestamps.py",
    "core/parse_refusal_codes.py",
    "core/attempt_policies.py",
    "core/strict_timestamp.py",
    "services/acquisitions.py",
    "services/assay_csv.py",
    "services/curation/remap_handler.py",
    "services/curation_errors.py",
    "services/ingestion_pipeline.py",
    "services/source_kinds.py",
    "services/unit_resolution.py",
    "workers/ingestion.py",
)

# Read back off a normalized row's `norm_metadata`, never off a job: a row left
# uncurated is a notice about that row, not a failed attempt.
_ROW_NOTICE_CODES = frozenset({"unit_incompatible", "unit_value_not_finite"})

_CODE_FIELDS = frozenset({"code", "error_code"})


def _string_constants(trees: dict[str, ast.Module]) -> dict[str, str]:
    """Map every module-level name bound to a plain string to that string."""
    constants: dict[str, str] = {}
    for tree in trees.values():
        for node in tree.body:
            if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Constant):
                continue
            if not isinstance(node.value.value, str):
                continue
            for target in node.targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = node.value.value
    return constants


def _code_parameter_positions(trees: dict[str, ast.Module]) -> dict[str, int]:
    """Map each callable that takes a `code` parameter to that parameter's index."""
    positions: dict[str, int] = {}
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for statement in node.body:
                    if isinstance(statement, ast.FunctionDef) and statement.name == "__init__":
                        names = [argument.arg for argument in statement.args.args[1:]]
                        if "code" in names:
                            positions[node.name] = names.index("code")
            elif isinstance(node, ast.FunctionDef):
                names = [argument.arg for argument in node.args.args]
                if "code" in names:
                    positions[node.name] = names.index("code")
    return positions


def _declared_codes() -> dict[str, set[str]]:
    """Collect every stable failure code the ingestion modules can produce."""
    trees = {path: ast.parse((_APP / path).read_text()) for path in _CODE_SOURCES}
    constants = _string_constants(trees)
    positions = _code_parameter_positions(trees)

    def resolve(node: ast.expr | None) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            return constants.get(node.id)
        return None

    # The destination service also declares HTTP-only admission refusals.
    codes: dict[str, set[str]] = {
        UploadDestinationError.code: {"services/upload_destination.py:UploadDestinationError"}
    }

    def record(value: str | None, origin: str) -> None:
        if value is not None:
            codes.setdefault(value, set()).add(origin)

    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for statement in node.body:
                    if isinstance(statement, ast.Assign) and any(
                        isinstance(target, ast.Name) and target.id == "code"
                        for target in statement.targets
                    ):
                        record(resolve(statement.value), f"{path}:{node.name}")
            elif isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if keyword.arg in _CODE_FIELDS:
                        record(resolve(keyword.value), path)
                callee = node.func.id if isinstance(node.func, ast.Name) else None
                index = positions.get(callee or "")
                if index is not None and len(node.args) > index:
                    record(resolve(node.args[index]), path)
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values, strict=True):
                    if isinstance(key, ast.Constant) and key.value in _CODE_FIELDS:
                        record(resolve(value), path)
            elif isinstance(node, ast.FunctionDef):
                arguments = node.args
                positional = arguments.posonlyargs + arguments.args
                offset = len(positional) - len(arguments.defaults)
                defaulted = list(zip(positional[offset:], arguments.defaults, strict=True))
                defaulted += [
                    (argument, default)
                    for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True)
                    if default is not None
                ]
                for argument, default in defaulted:
                    if argument.arg in _CODE_FIELDS:
                        record(resolve(default), path)

    for code in _ROW_NOTICE_CODES:
        codes.pop(code, None)
    return codes


def test_every_code_ingestion_can_raise_has_a_policy():
    missing = {
        code: sorted(origins)
        for code, origins in _declared_codes().items()
        if code not in FAILURE_POLICIES
    }
    assert missing == {}, (
        "these ingestion failure codes have no retry policy; add them to "
        f"app/core/attempt_policies.py: {missing}"
    )


def test_the_scan_finds_the_codes_the_pipeline_is_known_to_raise():
    # Without this, a scanner that silently stopped matching would make the
    # coverage test above pass by finding nothing.
    declared = _declared_codes()
    assert {
        "assay_csv_invalid",
        "assay_duplicate_result",
        "assay_sample_metadata_conflict",
        "assay_unit_incompatible",
        "attempt_lease_expired",
        "curation_failed",
        "duplicate_timestamp",
        "invalid_worker_payload",
        "no_columns_matched_metric_catalog",
        "no_rows_parsed",
        "non_finite_value",
        "remap_metric_reprocess_failed",
        "source_file_missing",
        "source_interpretation_unsupported",
        "timestamp_format_invalid",
        "unknown_analyte",
        "unknown_unit",
    } <= set(declared)


def test_the_registry_declares_no_code_ingestion_cannot_raise():
    # The unclassified code has no raise site by definition: it is what an
    # unnamed failure falls back to.
    assert set(FAILURE_POLICIES) - {UNCLASSIFIED_FAILURE_CODE} == set(_declared_codes())


def test_every_failure_code_has_a_safe_user_facing_cause():
    generic = sorted(
        code
        for code in FAILURE_POLICIES
        if code != UNCLASSIFIED_FAILURE_CODE
        and safe_failure_message(code, {}) == GENERIC_FAILURE_MESSAGE
    )
    assert generic == [], (
        "these codes fall back to the generic cause; add a sentence to "
        f"app/services/ingestion_failure_messages.py: {generic}"
    )


@pytest.mark.parametrize(
    "code",
    ["assay_csv_invalid", "no_rows_parsed", "csv_parse_invalid", "duplicate_timestamp"],
)
def test_malformed_input_is_never_retried(code: str):
    policy = policy_for(code)
    assert policy.automatic_retry is False
    assert policy.operator_retry is False


@pytest.mark.parametrize("code", ["unknown_analyte", "unknown_unit", "source_file_missing"])
def test_catalog_and_storage_identity_waits_for_an_operator(code: str):
    policy = policy_for(code)
    assert policy.automatic_retry is False
    assert policy.operator_retry is True


def test_storage_unavailability_is_separate_from_a_missing_file():
    assert policy_for("assay_source_read_failed").automatic_retry is True
    assert policy_for("source_file_missing").automatic_retry is False


def test_an_unclassified_failure_takes_the_declared_default():
    assert policy_for(None) is DEFAULT_POLICY
    assert policy_for("something_nobody_declared") is DEFAULT_POLICY
    assert policy_for(UNCLASSIFIED_FAILURE_CODE) is DEFAULT_POLICY
    assert DEFAULT_POLICY.automatic_retry is True


def test_backoff_is_exponential_and_capped():
    policy = DEFAULT_POLICY
    assert [policy.backoff_seconds(attempt) for attempt in (1, 2, 3, 4)] == [1, 2, 4, 8]
    assert policy.backoff_seconds(64) == 300


def test_a_dimension_refusal_names_the_row_it_came_from():
    message = safe_failure_message(
        "assay_unit_incompatible",
        {"row": 4, "analyte": "glucose", "unit": "cm", "canonical_unit": "g/L"},
    )

    assert message == (
        "Row 4 reports glucose in cm, which cannot be converted to g/L. "
        "Correct the unit and upload the file again."
    )


@pytest.mark.parametrize("missing", ["row", "analyte", "unit", "canonical_unit"])
def test_a_dimension_refusal_missing_one_field_still_says_what_happened(missing: str):
    detail = {"row": 4, "analyte": "glucose", "unit": "cm", "canonical_unit": "g/L"}
    del detail[missing]

    message = safe_failure_message("assay_unit_incompatible", detail)

    assert message == "A row reports a unit that cannot be converted to its analyte's unit."
    assert message != GENERIC_FAILURE_MESSAGE


def test_ingestion_runs_five_attempts_on_a_minute_lease_doubling_its_backoff():
    db = OwnedSourceLeaseDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    now = datetime(2026, 10, 22, 12, tzinfo=timezone.utc)
    leases = []

    class _LeaseRecordingBug:
        def __init__(self, db, **kwargs):
            pass

        def reprocess(self, **kwargs):
            leases.append(kwargs["job"].lease_expires_at - kwargs["job"].claimed_at)
            raise KeyError("variables")

    db.database_clock = now
    worker = IngestionWorker(db, pipeline_cls=_LeaseRecordingBug)
    delays = []
    while job.status == "pending":
        with pytest.raises(KeyError):
            worker.run_once(actor="worker")
        if job.status == "pending":
            delays.append(job.available_at - now)

    assert leases == [timedelta(seconds=60)] * 5
    assert delays == [timedelta(seconds=seconds) for seconds in (1, 2, 4, 8)]
    assert (job.status, job.failure_kind, job.job_attempt) == ("dead_letter", "exhausted", 5)


def test_a_looser_policy_ceiling_dead_letters_where_the_claim_stops(monkeypatch):
    monkeypatch.setattr(
        attempt_policies,
        "FAILURE_POLICIES",
        {UNCLASSIFIED_FAILURE_CODE: RetryPolicy(True, True, max_attempts=12)},
    )
    db = OwnedSourceLeaseDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    job.max_attempts = 12

    class _Bug:
        def __init__(self, db, **kwargs):
            pass

        def reprocess(self, **kwargs):
            raise KeyError("variables")

    worker = IngestionWorker(db, pipeline_cls=_Bug)
    while job.status == "pending":
        with pytest.raises(KeyError):
            worker.run_once(actor="worker")

    assert (job.status, job.failure_kind, job.job_attempt) == ("dead_letter", "exhausted", 5)


def test_an_expired_lease_backs_off_no_longer_than_five_minutes(monkeypatch):
    monkeypatch.setattr(
        attempt_policies,
        "FAILURE_POLICIES",
        {"attempt_lease_expired": RetryPolicy(True, True, max_attempts=12)},
    )
    monkeypatch.setattr(
        attempt_policies,
        "FAMILY_POLICIES",
        {"ingestion": replace(attempt_policies.FAMILY_POLICIES["ingestion"], max_attempts=12)},
    )
    db = OwnedSourceLeaseDB()
    job = enqueue_reprocess_job(db, data_source_id=str(uuid4()), actor="curator")
    now = datetime(2026, 10, 22, 12, tzinfo=timezone.utc)
    job.max_attempts = 12
    db.database_clock = now
    delays = []
    for attempt in (8, 9, 10, 11):
        job.status = "running"
        job.job_attempt = attempt
        job.lease_expires_at = now - timedelta(seconds=1)
        IngestionWorker(db).reap_expired_leases()
        delays.append(job.available_at - now)

    assert delays == [timedelta(seconds=seconds) for seconds in (128, 256, 300, 300)]
