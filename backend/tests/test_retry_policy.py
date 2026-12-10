"""Ingestion retry: the policy each failure code takes, its attempts and its backoff."""

from __future__ import annotations

from datetime import timedelta
from typing import cast

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.attempt_policies import (
    DEFAULT_POLICY,
    UNCLASSIFIED_FAILURE_CODE,
    capped_backoff,
    policy_for,
)
from app.db.seeds.workspaces import LEGACY_QUARANTINE_ID
from app.models.domain import DataSource, IngestionJob, Job, Run
from app.services.ingestion_failure_messages import (
    GENERIC_FAILURE_MESSAGE,
    safe_failure_message,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.initiating_authority import host_operator
from app.workers.ingestion import IngestionWorker, enqueue_reprocess_job
from tests.ingestion_job_fixtures import make_ingestion_job_due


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


def test_backoff_doubles_from_its_base_and_stops_at_its_cap():
    delays = [capped_backoff(attempt, base=1, factor=2, cap=300) for attempt in (1, 2, 3, 4)]
    assert delays == [1, 2, 4, 8]
    assert capped_backoff(64, base=1, factor=2, cap=300) == 300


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


@pytest.mark.integration
def test_ingestion_runs_five_attempts_on_a_minute_lease_doubling_its_backoff(guarded_database):
    engine = create_engine(guarded_database.database_url)
    leases = []

    class _LeaseRecordingBug:
        def __init__(self, db, **kwargs):
            self.db = db

        def reprocess(self, **kwargs):
            claimed = self.db.get_one(Job, kwargs["job"].id)
            leases.append(claimed.lease_expires_at - claimed.claimed_at)
            raise KeyError("variables")

    try:
        with Session(engine) as db:
            run = Run(workspace_id=LEGACY_QUARANTINE_ID, name="retry policy", status="draft")
            db.add(run)
            db.flush()
            source = DataSource(
                workspace_id=LEGACY_QUARANTINE_ID, run_id=run.id, source_type="csv_upload"
            )
            db.add(source)
            db.flush()
            job_id = enqueue_reprocess_job(
                db,
                host_operator("curator", LEGACY_QUARANTINE_ID),
                data_source_id=str(source.id),
                actor="curator",
            ).id
            db.commit()
        delays = []
        for _ in range(5):
            with Session(engine) as db:
                with pytest.raises(KeyError):
                    IngestionWorker(
                        db, pipeline_cls=cast(type[IngestionPipeline], _LeaseRecordingBug)
                    ).run_once(actor="worker")
            with Session(engine) as db:
                generation, job = db.get_one(IngestionJob, job_id), db.get_one(Job, job_id)
                if job.state == "queued":
                    assert generation.last_error_at is not None
                    delays.append(job.run_after - generation.last_error_at)
            make_ingestion_job_due(engine, job_id)
    finally:
        engine.dispose()

    assert leases == [timedelta(seconds=60)] * 5
    assert [int(delay.total_seconds()) for delay in delays] == [1, 2, 4, 8]
    assert (generation.status, generation.failure_kind, generation.job_attempt) == (
        "dead_letter",
        "exhausted",
        5,
    )
    assert job.state == "failed"
