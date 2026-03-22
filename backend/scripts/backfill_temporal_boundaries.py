#!/usr/bin/env python
"""Backfill missing run temporal boundaries from stored measurements."""

import argparse
import logging
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.domain import Run
from app.services.run_temporal_boundaries import compute_run_temporal_boundaries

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


def backfill_run_temporal_boundaries(
    session: Session,
    run: Run,
    *,
    dry_run: bool = False,
) -> bool:
    """Backfill one run if its start boundary is currently missing."""
    if run.run_start_ts_utc is not None:
        return False

    boundaries = compute_run_temporal_boundaries(session, str(run.id))
    if boundaries.run_start_ts_utc is None or boundaries.run_end_ts_utc is None:
        logger.warning("Skipping run %s; no derivable temporal boundaries", run.id)
        return False

    if dry_run:
        logger.info(
            "Would update run %s: %s -> %s (%s)",
            run.id,
            boundaries.run_start_ts_utc.isoformat(),
            boundaries.run_end_ts_utc.isoformat(),
            boundaries.source,
        )
        return True

    run.run_start_ts_utc = boundaries.run_start_ts_utc
    run.run_end_ts_utc = boundaries.run_end_ts_utc
    session.flush()
    logger.info(
        "Updated run %s: %s -> %s (%s)",
        run.id,
        boundaries.run_start_ts_utc.isoformat(),
        boundaries.run_end_ts_utc.isoformat(),
        boundaries.source,
    )
    return True


def main() -> None:
    """Backfill missing run temporal boundaries."""
    parser = argparse.ArgumentParser(
        description="Backfill run temporal boundaries from measurements",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without applying them",
    )
    args = parser.parse_args()

    engine = create_engine(get_database_url())
    session_local = sessionmaker(bind=engine)

    with session_local() as session:
        runs = (
            session.query(Run)
            .filter(Run.run_start_ts_utc.is_(None))
            .order_by(Run.created_at.asc())
            .all()
        )

        logger.info("Found %s runs with NULL run_start_ts_utc", len(runs))
        updated = 0
        for run in runs:
            if backfill_run_temporal_boundaries(session, run, dry_run=args.dry_run):
                updated += 1

        if args.dry_run:
            session.rollback()
            logger.info("Dry run complete; %s runs would be updated", updated)
            return

        session.commit()
        logger.info("Backfill complete; updated %s runs", updated)


if __name__ == "__main__":
    main()
