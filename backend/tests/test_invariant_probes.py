"""The operations invariant probes run on the current schema and pass on legal rows."""

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.workers import job_queue
from app.workers.ingestion import INGESTION_KIND
from tests.ops_host_fixtures import OPS
from tests.unit_resolution_support import authorize_ingest_api_key, keyed, seed_failed_source

pytestmark = pytest.mark.integration


def _probe_counts() -> dict[str, int]:
    lines = (OPS / "invariant-probes.sql").read_text().splitlines()
    sql = "\n".join(line for line in lines if not line.startswith("\\"))
    statements = [statement for statement in sql.split(";") if "AS violations" in statement]
    with SessionLocal() as db:
        return dict(tuple(db.execute(text(statement)).one()) for statement in statements)


def test_every_probe_counts_no_violation_with_queued_and_claimed_ingestion(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, "probe-technician", role="technician")
    headers = {"X-Api-Key": "probe-technician"}
    for _ in range(2):
        _run_id, _source_id, [job_id] = seed_failed_source("source_file_missing")
        retried = client.post(f"/api/ingestions/{job_id}/retry", headers=keyed(headers))
        assert retried.status_code == 202, retried.text
    with SessionLocal() as db:
        assert job_queue.claim(db, INGESTION_KIND, owner="probe-worker") is not None
        db.commit()

    counts = _probe_counts()

    assert counts["J2"] == 0
    assert {code: count for code, count in counts.items() if count and code != "AU7"} == {}


def test_probe_j2_counts_a_pending_generation_no_worker_will_claim(
    requires_postgres, client, monkeypatch
):
    authorize_ingest_api_key(monkeypatch, "probe-technician", role="technician")
    _run_id, source_id, _jobs = seed_failed_source("source_file_missing")
    with SessionLocal() as db:
        db.execute(
            text("INSERT INTO ingestion_jobs (data_source_id) VALUES (:source)"),
            {"source": source_id},
        )
        db.commit()

    assert _probe_counts()["J2"] == 1
