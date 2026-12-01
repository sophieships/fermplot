"""Ingestion retry: the policy each failure code takes, its attempts and its backoff."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.core import attempt_policies
from app.core.attempt_policies import (
    DEFAULT_POLICY,
    UNCLASSIFIED_FAILURE_CODE,
    RetryPolicy,
    policy_for,
)
from app.services.ingestion_failure_messages import (
    GENERIC_FAILURE_MESSAGE,
    safe_failure_message,
)
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.db_doubles import OwnedSourceLeaseDB


@pytest.mark.parametrize(
    "code",
    ["assay_csv_invalid", "no_rows_parsed", "csv_parse_invalid", "duplicate_timestamp"],
)
def test_malformed_input_is_never_retried(code: str):
    policy = policy_for(code)
    assert policy.automatic_retry is False
    assert policy.operator_retry is False


@pytest.mark.parametrize(
    "code",
    ["unknown_analyte", "unknown_unit", "source_file_missing", "source_checksum_mismatch"],
)
def test_catalog_and_storage_identity_waits_for_an_operator(code: str):
    policy = policy_for(code)
    assert policy.automatic_retry is False
    assert policy.operator_retry is True


def test_storage_unavailability_is_separate_from_a_missing_file():
    assert policy_for("source_read_failed").automatic_retry is True
    assert policy_for("source_file_missing").automatic_retry is False


def test_an_unclassified_failure_takes_the_declared_default():
    assert policy_for(None) is DEFAULT_POLICY
    assert policy_for("something_nobody_declared") is DEFAULT_POLICY
    assert policy_for(UNCLASSIFIED_FAILURE_CODE) is DEFAULT_POLICY
    assert DEFAULT_POLICY.automatic_retry is True


@pytest.mark.parametrize(
    ("bounds", "message"),
    [({"max_attempts": 0}, "max_attempts"), ({"max_backoff_seconds": 0}, "max_backoff_seconds")],
)
def test_a_policy_that_would_never_attempt_or_never_wait_is_refused(bounds, message):
    with pytest.raises(ValueError, match=message):
        RetryPolicy(True, True, **bounds)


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


@pytest.mark.parametrize(
    ("reason", "species", "why"),
    [
        ("metric_species_missing", None, "broth_density names no species"),
        ("species_formula_missing", "product", "species product has none"),
        (
            "reported_as_not_convertible",
            "nitrogen",
            "a mole of the species of broth_density does not hold one mole of nitrogen",
        ),
    ],
)
def test_a_refusal_with_no_species_to_convert_through_says_why(reason, species, why):
    message = safe_failure_message(
        "assay_unit_incompatible",
        {
            "row": 4,
            "analyte": "broth_density",
            "unit": "mM",
            "canonical_unit": "g/L",
            "reason": reason,
            "species": species,
        },
    )

    assert message == (
        "Row 4 reports broth_density in mM, which converts to g/L only through a species "
        f"formula, and {why}. Correct the unit and upload the file again."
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
