"""Re-run ingestion for every time-series data source in a workspace that holds no normalized rows.

The workspace-wide form of ``POST /api/ingestions/{data_source_id}/reprocess``.
Corpus runs are put back on the start the loader gave them after the rerun,
inside the same per-source commit (#546).
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.db.backfill_corpus_timestamps import RunOutcome, rebase_run_timestamps
from app.models.domain import (
    DataSource,
    DataSourceKind,
    IngestionJob,
    MeasurementNormalized,
    MeasurementType,
    Run,
    Workspace,
)
from app.services.ingestion_pipeline import IngestionPipeline
from app.services.run_data_revisions import bump_run_data_revisions

logger = logging.getLogger(__name__)

DEFAULT_ACTOR = "reprocess-uploads"
IN_FLIGHT_JOB_STATUSES = frozenset({"pending", "running"})


class ReprocessUploadsError(RuntimeError):
    """Raised when the reprocess sweep cannot run safely."""


@dataclass(frozen=True)
class DataSourceOutcome:
    """What one data source did; outcome is reprocessed, would-reprocess or failed."""

    data_source_id: UUID
    source_name: str
    run_id: UUID
    outcome: str
    rows_curated: int = 0
    restamped: bool = False
    measurements_restamped: int = 0
    error: str | None = None


@dataclass(frozen=True)
class ReprocessResult:
    """What one sweep found and what it changed."""

    workspace_id: UUID
    workspace_slug: str
    metric_catalog_size: int
    empty_data_sources: int
    outcomes: tuple[DataSourceOutcome, ...]
    dry_run: bool

    @property
    def failures(self) -> tuple[DataSourceOutcome, ...]:
        """Outcomes that raised out of the pipeline."""
        return tuple(outcome for outcome in self.outcomes if outcome.outcome == "failed")


def _workspace(db: Session, slug: str) -> Workspace:
    """Return the workspace to sweep.

    Raises:
        ReprocessUploadsError: If no workspace holds the slug.
    """
    workspace = db.query(Workspace).filter(Workspace.slug == slug).first()
    if workspace is None:
        raise ReprocessUploadsError(
            f"No workspace with slug {slug!r}. List them with "
            "`python -m app.db.operator_database inventory`."
        )
    return workspace


def find_empty_data_sources(db: Session, workspace_id: UUID) -> list[DataSource]:
    """Return time-series data sources with no normalized rows and no in-flight job.

    Assay sources are excluded: an empty ``measurements_normalized`` is their
    normal state, so every healthy one would be swept (#644).
    """
    normalized_source_ids = {
        row[0]
        for row in db.query(MeasurementNormalized.data_source_id)
        .join(DataSource, DataSource.id == MeasurementNormalized.data_source_id)
        .filter(DataSource.workspace_id == workspace_id)
        .distinct()
        .all()
    }
    candidates = (
        db.query(DataSource)
        .filter(
            DataSource.workspace_id == workspace_id,
            DataSource.source_kind != DataSourceKind.ASSAY,
        )
        .order_by(DataSource.ingested_at, DataSource.id)
        .all()
    )

    empty: list[DataSource] = []
    for data_source in candidates:
        if data_source.id in normalized_source_ids:
            continue
        newest_job = (
            db.query(IngestionJob)
            .filter(IngestionJob.data_source_id == data_source.id)
            .order_by(IngestionJob.created_at.desc())
            .first()
        )
        if newest_job is None:
            continue
        if newest_job.status in IN_FLIGHT_JOB_STATUSES:
            logger.warning(
                "Skipping data source %s: job %s is %s",
                data_source.id,
                newest_job.id,
                newest_job.status,
            )
            continue
        empty.append(data_source)
    return empty


def _corpus_anchor(db: Session, run_id: UUID) -> datetime | None:
    """Return the corpus start a reprocessed run is put back on; None if not corpus data.

    Must be read before the rerun: the rerun rebuilds the boundaries from rows
    that carry no absolute times, so the start survives nowhere else.
    """
    run = db.get(Run, run_id)
    if run is None or not (run.run_metadata or {}).get("corpus_run_key"):
        return None
    if run.run_start_ts_utc is None:
        logger.warning(
            "Corpus run %s has no start timestamp, so reprocessing it cannot restate "
            "its absolute times; place it on the calendar with "
            "`python -m app.db.backfill_corpus_timestamps --rebase-starts`",
            run_id,
        )
        return None
    return run.run_start_ts_utc


def _restamp_corpus_run(
    db: Session,
    run_id: UUID,
    corpus_start: datetime | None,
) -> RunOutcome | None:
    """Restate a reprocessed corpus run's clock from ``corpus_start``; None if not corpus data.

    Raises:
        ReprocessUploadsError: If the run disappeared during the rerun.
    """
    if corpus_start is None:
        return None
    run = db.get(Run, run_id)
    if run is None:
        raise ReprocessUploadsError(
            f"Run {run_id} disappeared while its data source was reprocessed, so its "
            "corpus timestamps could not be restated."
        )
    return rebase_run_timestamps(db, run, run_start=corpus_start)


def reprocess_workspace_uploads(
    db: Session,
    *,
    workspace_slug: str,
    actor: str = DEFAULT_ACTOR,
    dry_run: bool = False,
    pipeline_cls: type[IngestionPipeline] = IngestionPipeline,
) -> ReprocessResult:
    """Re-run ingestion for every empty data source in one workspace, committing per data source.

    Raises:
        ReprocessUploadsError: If the workspace does not exist or the metric
            catalog is empty.
    """
    workspace = _workspace(db, workspace_slug)
    catalog_size = db.query(MeasurementType).count()
    if catalog_size == 0 and not dry_run:
        raise ReprocessUploadsError(
            "The metric catalog is empty, so reprocessing would normalize nothing "
            "again. Seed it first with `python -m app.db.seeds.runner metrics`."
        )

    empty_sources = find_empty_data_sources(db, workspace.id)
    outcomes: list[DataSourceOutcome] = []
    for data_source in empty_sources:
        corpus_start = _corpus_anchor(db, data_source.run_id)
        if dry_run:
            outcomes.append(
                DataSourceOutcome(
                    data_source_id=data_source.id,
                    source_name=data_source.source_name,
                    run_id=data_source.run_id,
                    outcome="would-reprocess",
                    restamped=corpus_start is not None,
                )
            )
            continue

        data_source_id = str(data_source.id)
        run_id = data_source.run_id
        source_name = data_source.source_name
        workspace_id = data_source.workspace_id
        try:
            job = pipeline_cls(db).reprocess(
                data_source_id=data_source_id,
                actor=actor,
                workspace_id=workspace_id,
            )
            rows_curated = int(((job.step_details or {}).get("curate") or {}).get(
                "rows_curated", 0
            ))
            restamp = _restamp_corpus_run(db, run_id, corpus_start)
            if job.status == "completed":
                run = db.get(Run, run_id)
                if run is not None and run.status == "draft":
                    run.status = "completed"
                bump_run_data_revisions(
                    db,
                    workspace_id=workspace_id,
                    run_ids=[run_id],
                )
            db.commit()
        except Exception as exc:  # noqa: BLE001 - one bad source must not stop the sweep
            db.rollback()
            logger.exception("Reprocess failed for data source %s", data_source_id)
            outcomes.append(
                DataSourceOutcome(
                    data_source_id=UUID(data_source_id),
                    source_name=source_name,
                    run_id=run_id,
                    outcome="failed",
                    error=str(exc),
                )
            )
            continue
        outcomes.append(
            DataSourceOutcome(
                data_source_id=UUID(data_source_id),
                source_name=source_name,
                run_id=run_id,
                outcome="reprocessed",
                rows_curated=rows_curated,
                restamped=restamp is not None,
                measurements_restamped=0 if restamp is None else restamp.measurements,
            )
        )

    return ReprocessResult(
        workspace_id=workspace.id,
        workspace_slug=workspace_slug,
        metric_catalog_size=catalog_size,
        empty_data_sources=len(empty_sources),
        outcomes=tuple(outcomes),
        dry_run=dry_run,
    )


def _outcome_detail(outcome: DataSourceOutcome) -> str:
    """Return the trailing detail one outcome line carries, if any."""
    if outcome.error:
        return f" — {outcome.error}"
    if outcome.outcome == "reprocessed":
        detail = f" — {outcome.rows_curated} rows curated"
        if outcome.restamped:
            detail += f", {outcome.measurements_restamped} corpus timestamps restamped"
        return detail
    if outcome.restamped:
        return " — would restamp corpus timestamps"
    return ""


def _report(result: ReprocessResult) -> None:
    """Print one sweep in the shape an operator reads at the terminal."""
    print(
        f"Workspace {result.workspace_slug!r} ({result.workspace_id}): "
        f"{result.metric_catalog_size} metric catalog rows, "
        f"{result.empty_data_sources} data source(s) with no normalized rows"
    )
    for outcome in result.outcomes:
        suffix = _outcome_detail(outcome)
        print(
            f"  [{outcome.outcome}] {outcome.source_name} "
            f"(data_source={outcome.data_source_id}, run={outcome.run_id}){suffix}"
        )
    if result.dry_run:
        print("(dry-run mode - no changes made)")


def main() -> int:
    """Sweep one workspace's empty uploads from the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--workspace",
        required=True,
        help="Slug of the workspace to sweep, e.g. demo-lab",
    )
    parser.add_argument("--actor", default=DEFAULT_ACTOR)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List the data sources that would be reprocessed and write nothing",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        result = reprocess_workspace_uploads(
            db,
            workspace_slug=args.workspace,
            actor=args.actor,
            dry_run=args.dry_run,
        )
    except ReprocessUploadsError as exc:
        db.rollback()
        parser.error(str(exc))
    finally:
        db.close()

    _report(result)
    if result.failures:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
