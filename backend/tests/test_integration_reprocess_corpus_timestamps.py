"""Reprocessing a corpus data source must not drop its absolute timestamps.

Issue #546: corpus CSVs carry relative hours only, so a rerun rebuilds curated
rows with ``ts_utc`` NULL and then lets the refreshed run boundaries slide onto
the upload time. The sweep has to put the run back on the start the loader gave
it and restate the absolute clock from there, without touching runs the loader
never created.

The only way a corpus data source reaches the workspace sweep is by being empty,
so these cases reuse the empty-metric-catalog fault to produce one and then mark
the run the way the corpus loader does.
"""

from __future__ import annotations

import hashlib
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.db.reprocess_uploads import reprocess_workspace_uploads
from app.db.seeds.runner import seed_metrics
from app.models.domain import Measurement, Run
from app.workers.ingestion import IngestionWorker

QA_SAMPLES = Path(__file__).resolve().parents[1] / "sample-data" / "v2" / "qa"
QUARANTINE_SLUG = "legacy-quarantine"
API_KEY = "test-reprocess-corpus-timestamps-key"
SAMPLE_FILE = "run_1001_clean.csv"
CORPUS_RUN_KEY = "company_history:0042"
# Years away from the upload time, so a restamp that used the upload anchor
# instead of the corpus start would be unmistakable.
CORPUS_START = datetime(2024, 3, 5, 6, 30, tzinfo=timezone.utc)


def _empty_corpus_data_source(client, monkeypatch, *, corpus: bool) -> dict:
    """Leave one empty data source in the quarantine workspace and mark its run.

    Emptying the metric catalog is what makes the upload normalize nothing, which
    is the only state the workspace sweep selects. The catalog is seeded again
    afterwards so the rerun can succeed.
    """
    monkeypatch.setenv("API_KEY_HASH", hashlib.sha256(API_KEY.encode()).hexdigest())
    with SessionLocal() as db:
        db.execute(text("DELETE FROM metric_mappings"))
        db.execute(text("DELETE FROM measurement_types"))
        db.commit()

    content = (QA_SAMPLES / SAMPLE_FILE).read_bytes()
    response = client.post(
        "/api/upload",
        data={"timezone": "UTC"},
        files={"file": (SAMPLE_FILE, io.BytesIO(content), "text/csv")},
        headers={"X-Api-Key": API_KEY},
    )
    assert response.status_code == 202, response.text
    payload = response.json()
    with SessionLocal() as db:
        assert IngestionWorker(db, heartbeat_session_factory=None).run_once() is not None
    detail = client.get(
        f"/api/ingestions/{payload['job_id']}",
        headers={"X-Api-Key": API_KEY},
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["status"] == "dead_letter"

    with SessionLocal() as db:
        run = db.get(Run, UUID(payload["run_id"]))
        assert run.run_start_ts_utc is None
        if corpus:
            run.run_metadata = {"corpus_run_key": CORPUS_RUN_KEY}
            run.run_start_ts_utc = CORPUS_START
        db.commit()
        seed_metrics(db)
    return payload


def _curated(db, run_id: UUID) -> list[Measurement]:
    return db.query(Measurement).filter(Measurement.run_id == run_id).all()


@pytest.mark.integration
def test_reprocess_restamps_a_corpus_run(requires_postgres, client, monkeypatch):
    """A reprocessed corpus run keeps its calendar position and its ts_utc."""
    payload = _empty_corpus_data_source(client, monkeypatch, corpus=True)

    with SessionLocal() as db:
        result = reprocess_workspace_uploads(db, workspace_slug=QUARANTINE_SLUG)

    assert result.failures == ()
    assert result.empty_data_sources == 1
    outcome = result.outcomes[0]
    assert outcome.outcome == "reprocessed"
    assert outcome.rows_curated > 0
    assert outcome.restamped is True

    with SessionLocal() as db:
        run = db.get(Run, UUID(payload["run_id"]))
        # The rerun derives boundaries from curated rows that carry no absolute
        # time, so without the restamp the run would sit at the upload time.
        assert run.run_start_ts_utc == CORPUS_START
        assert run.data_revision == 1
        measurements = _curated(db, run.id)
        assert measurements
        assert [m for m in measurements if m.ts_utc is None] == []
        for measurement in measurements:
            assert measurement.ts_utc == CORPUS_START + timedelta(hours=measurement.time_hours)
        assert outcome.measurements_restamped == len(
            [m for m in measurements if m.time_hours is not None]
        )
        assert run.run_end_ts_utc == max(m.ts_utc for m in measurements)


@pytest.mark.integration
def test_reprocess_leaves_a_non_corpus_run_relative(requires_postgres, client, monkeypatch):
    """An operator's own upload takes exactly the path it took before #546."""
    payload = _empty_corpus_data_source(client, monkeypatch, corpus=False)

    with SessionLocal() as db:
        result = reprocess_workspace_uploads(db, workspace_slug=QUARANTINE_SLUG)

    assert result.failures == ()
    outcome = result.outcomes[0]
    assert outcome.outcome == "reprocessed"
    assert outcome.rows_curated > 0
    assert outcome.restamped is False
    assert outcome.measurements_restamped == 0

    with SessionLocal() as db:
        run = db.get(Run, UUID(payload["run_id"]))
        measurements = _curated(db, run.id)
        assert measurements
        # Relative-only measurements, and boundaries derived from the upload
        # anchor: the behaviour the sweep has always had.
        assert [m for m in measurements if m.ts_utc is not None] == []
        assert run.run_start_ts_utc is not None
        assert run.run_start_ts_utc != CORPUS_START
        assert run.data_revision == 1


@pytest.mark.integration
def test_dry_run_reports_the_restamp_without_writing(requires_postgres, client, monkeypatch):
    """A preview says the corpus run would be restamped and writes nothing."""
    payload = _empty_corpus_data_source(client, monkeypatch, corpus=True)

    with SessionLocal() as db:
        preview = reprocess_workspace_uploads(db, workspace_slug=QUARANTINE_SLUG, dry_run=True)

    assert preview.empty_data_sources == 1
    outcome = preview.outcomes[0]
    assert outcome.outcome == "would-reprocess"
    assert outcome.restamped is True
    assert outcome.measurements_restamped == 0

    with SessionLocal() as db:
        run = db.get(Run, UUID(payload["run_id"]))
        assert run.run_start_ts_utc == CORPUS_START
        assert run.data_revision == 0
        assert _curated(db, run.id) == []
