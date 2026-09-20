#!/usr/bin/env python
"""Backfill missing run temporal boundaries from persisted origins.

Runs without an absolute origin stay NULL.
Usage: python scripts/backfill_temporal_boundaries.py --workspace UUID [--dry-run]
"""

import argparse
import logging
import os
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.domain import AuditAction, Run, TargetType
from app.services.audit import log_event
from app.services.audit_context import AuditContext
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
    previous = (run.run_start_ts_utc, run.run_end_ts_utc)
    result = refresh_run_temporal_boundaries(
        session,
        run,
        dry_run=dry_run,
        log=logger,
    )
    if result.start_ts_utc is None or result.end_ts_utc is None:
        return False
    if previous == (result.start_ts_utc, result.end_ts_utc):
        return False

    if dry_run:
        logger.info(
            "Run %s would be updated: start=%s end=%s",
            run.id,
            result.start_ts_utc.isoformat(),
            result.end_ts_utc.isoformat(),
        )
        return True

    session.flush()
    logger.info(
        "Run %s updated: start=%s end=%s",
        run.id,
        result.start_ts_utc.isoformat(),
        result.end_ts_utc.isoformat(),
    )
    return True


def backfill_runs(
    session: Session,
    workspace_id: UUID,
    run_ids: list[UUID],
    *,
    dry_run: bool = False,
) -> tuple[int, int]:
    """Commit each run and its outcome independently so interrupted batches resume."""
    updated = failed = 0
    for run_id in run_ids:
        try:
            with session.begin_nested():
                run = session.query(Run).filter(
                    Run.id == run_id, Run.workspace_id == workspace_id,
                ).with_for_update().one()
                changed = backfill_run_temporal_boundaries(session, run, dry_run=dry_run)
                if not dry_run:
                    if changed:
                        bump_run_data_revisions(
                            session, workspace_id=workspace_id, run_ids=[run_id],
                        )
                    _record_outcome(
                        session, workspace_id, run_id, "updated" if changed else "unchanged"
                    )
            if dry_run:
                session.rollback()
            else:
                session.commit()
            updated += int(changed)
        except Exception as exc:
            session.rollback()
            logger.exception("Failed to backfill run %s", run_id)
            if not dry_run:
                _record_outcome(session, workspace_id, run_id, "failed", type(exc).__name__)
                session.commit()
            failed += 1
    return updated, failed


def _record_outcome(
    session: Session,
    workspace_id: UUID,
    run_id: UUID,
    status: str,
    error_type: str | None = None,
) -> None:
    staged = log_event(
        session, ctx=AuditContext.system(), action=AuditAction.UPDATE,
        target_type=TargetType.RUN, target_id=str(run_id), workspace_id=workspace_id,
        after={"operation": "backfill_temporal_boundaries", "status": status,
               "error_type": error_type},
    )
    if not staged:
        raise RuntimeError("Temporal-boundary backfill outcome was not recorded")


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

        updated, failed = backfill_runs(
            session, workspace.id, [run.id for run in runs], dry_run=args.dry_run,
        )
        logger.info(
            "%s: updated %s runs, %s failed",
            "DRY RUN" if args.dry_run else "BACKFILL COMPLETE", updated, failed,
        )


if __name__ == "__main__":
    main()
