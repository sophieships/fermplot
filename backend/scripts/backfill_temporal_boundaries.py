#!/usr/bin/env python
"""Backfill missing run temporal boundaries from persisted measurements.

Absolute ``ts_utc`` is used first, then the earliest upload timestamp plus ``time_hours``;
runs with no usable measurements stay NULL.
Usage: python scripts/backfill_temporal_boundaries.py [--dry-run]
"""

import argparse
import logging
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.domain import Run
from app.services.run_temporal_boundaries import refresh_run_temporal_boundaries
from app.services.run_data_revisions import bump_run_data_revisions
from scripts.workspace_cli import resolve_workspace

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def get_database_url() -> str:
    """Get database URL from environment."""
    url = os.getenv("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL environment variable not set")
    return url


def find_runs_missing_temporal_boundaries(
    session: Session,
    workspace_id,
) -> list[Run]:
    """Return runs that still need their start boundary backfilled."""
    return (
        session.query(Run)
        .filter(
            Run.workspace_id == workspace_id,
            Run.run_start_ts_utc.is_(None),
        )
        .order_by(Run.created_at.asc())
        .all()
    )


def backfill_run_temporal_boundaries(
    session: Session,
    run: Run,
    *,
    dry_run: bool = False,
) -> bool:
    """Derive and optionally persist temporal boundaries for one run."""
    result = refresh_run_temporal_boundaries(
        session,
        run,
        overwrite_existing=False,
        dry_run=dry_run,
        log=logger,
    )
    if result is None or result.start_ts_utc is None or result.end_ts_utc is None:
        return False

    if dry_run:
        logger.info(
            "Run %s would be updated: start=%s end=%s source=%s",
            run.id,
            result.start_ts_utc.isoformat(),
            result.end_ts_utc.isoformat(),
            result.source,
        )
        return True

    session.flush()
    logger.info(
        "Run %s updated: start=%s end=%s source=%s",
        run.id,
        result.start_ts_utc.isoformat(),
        result.end_ts_utc.isoformat(),
        result.source,
    )
    return True


def main() -> None:
    """Backfill missing run temporal boundaries."""
    parser = argparse.ArgumentParser(
        description="Backfill missing run temporal boundaries",
    )
    parser.add_argument(
        "--workspace",
        required=True,
        help="Target workspace UUID or slug",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without applying them",
    )
    args = parser.parse_args()

    if args.dry_run:
        logger.info("DRY RUN - No changes will be made")

    engine = create_engine(get_database_url())
    session_local = sessionmaker(bind=engine)

    with session_local() as session:
        workspace = resolve_workspace(session, args.workspace)
        runs = find_runs_missing_temporal_boundaries(session, workspace.id)
        logger.info("Found %s runs missing temporal boundaries", len(runs))

        updated = 0
        failed = 0
        updated_run_ids = []
        for index, run in enumerate(runs, start=1):
            logger.info("Processing run %s/%s: %s", index, len(runs), run.id)
            try:
                if backfill_run_temporal_boundaries(session, run, dry_run=args.dry_run):
                    updated += 1
                    if not args.dry_run:
                        updated_run_ids.append(run.id)
            except Exception:
                logger.exception("Failed to backfill run %s", run.id)
                failed += 1

        if args.dry_run:
            logger.info(
                "DRY RUN SUMMARY: would update %s runs, %s failed",
                updated,
                failed,
            )
            session.rollback()
        else:
            bump_run_data_revisions(
                session,
                workspace_id=workspace.id,
                run_ids=updated_run_ids,
            )
            session.commit()
            logger.info(
                "BACKFILL COMPLETE: updated %s runs, %s failed",
                updated,
                failed,
            )


if __name__ == "__main__":
    main()
