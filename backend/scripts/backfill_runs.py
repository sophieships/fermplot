#!/usr/bin/env python
"""Idempotent backfill script to create Run records for legacy uploaded files.

This script:
1. Finds UploadedFiles without corresponding Run records
2. Creates Run per UploadedFile (idempotent: skip if exists)
3. Creates DataSource linking UploadedFile to Run
4. Updates Measurement.run_id from file_id
5. Sets time_source='unknown' for legacy data (per time model policy)

Usage:
    python scripts/backfill_runs.py --dry-run  # Preview changes
    python scripts/backfill_runs.py            # Apply changes
"""

import argparse
import logging
import os
import sys
from datetime import datetime, timezone as tz
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Add parent directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import create_engine, func, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.domain import DataSource, Measurement, Run, UploadedFile

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

BATCH_SIZE = 100


def get_database_url() -> str:
    """Get database URL from environment."""
    url = os.getenv('DATABASE_URL')
    if not url:
        raise RuntimeError('DATABASE_URL environment variable not set')
    return url


def find_orphan_files(session: Session) -> list[UploadedFile]:
    """Find UploadedFiles without corresponding DataSource (hence no Run)."""
    # Find files that have no DataSource pointing to them
    subquery = session.query(DataSource.uploaded_file_id).filter(
        DataSource.uploaded_file_id.isnot(None)
    ).subquery()

    orphan_files = session.query(UploadedFile).filter(
        ~UploadedFile.id.in_(subquery)
    ).all()

    return orphan_files


def create_run_for_file(
    session: Session,
    uploaded_file: UploadedFile,
    dry_run: bool = False
) -> tuple[Run | None, DataSource | None]:
    """Create Run and DataSource for an uploaded file.

    Returns:
        Tuple of (Run, DataSource) or (None, None) if dry_run.
    """
    # Extract timezone from upload_metadata if available
    metadata = uploaded_file.upload_metadata or {}
    file_timezone = metadata.get('timezone')
    if file_timezone:
        try:
            ZoneInfo(file_timezone)
        except ZoneInfoNotFoundError:
            logger.warning(
                "Invalid timezone '%s' in upload metadata; defaulting to UTC",
                file_timezone,
            )
            file_timezone = None
    if not file_timezone:
        file_timezone = 'UTC'

    run_name = Path(uploaded_file.filename).stem

    if dry_run:
        logger.info(
            f"  Would create Run: name='{run_name}', "
            f"timezone='{file_timezone}'"
        )
        return None, None

    # Create Run record
    run = Run(
        name=run_name,
        status='completed',
        timezone=file_timezone,
        run_metadata={
            'source_file': uploaded_file.filename,
            'backfilled': True,
            'backfill_timestamp': datetime.now(tz.utc).isoformat(),
        }
    )
    session.add(run)
    session.flush()

    # Create DataSource linking file to run
    # We don't have the original file content for checksum, leave it null
    data_source = DataSource(
        run_id=run.id,
        uploaded_file_id=uploaded_file.id,
        source_type='csv_upload',
        source_name=uploaded_file.filename,
        checksum=None,  # Not available for legacy files
        ingested_at=uploaded_file.created_at or datetime.now(tz.utc),
        source_metadata={'backfilled': True}
    )
    session.add(data_source)
    session.flush()

    logger.info(f"  Created Run {run.id} and DataSource {data_source.id}")
    return run, data_source


def update_measurements_for_run(
    session: Session,
    file_id: int,
    run_id: int,
    dry_run: bool = False
) -> int:
    """Update Measurement.run_id for all measurements from a file.

    Also sets time_source='unknown' for legacy data per time model policy.

    Returns:
        Number of measurements updated.
    """
    count = session.query(Measurement).filter(
        Measurement.file_id == file_id,
        Measurement.run_id.is_(None)
    ).count()

    if dry_run:
        logger.info(f"  Would update {count} measurements with run_id={run_id}")
        return count

    if count == 0:
        return 0

    # Update in batches using a SELECT-then-UPDATE loop for Postgres compatibility
    updated = 0
    while True:
        id_rows = session.execute(
            text("""
                SELECT id
                FROM measurements
                WHERE file_id = :file_id
                  AND run_id IS NULL
                ORDER BY id
                LIMIT :batch_size
            """),
            {'file_id': file_id, 'batch_size': BATCH_SIZE}
        ).fetchall()

        if not id_rows:
            break

        ids = [row[0] for row in id_rows]
        session.execute(
            text("""
                UPDATE measurements
                SET run_id = :run_id,
                    time_source = COALESCE(time_source, 'unknown')
                WHERE id = ANY(:ids)
            """),
            {'run_id': run_id, 'ids': ids}
        )
        session.commit()
        updated += len(ids)
        if updated < count:
            logger.info(f"    Updated {min(updated, count)}/{count} measurements...")

    return count


def run_verification_queries(session: Session) -> dict:
    """Run verification queries to check backfill status."""
    # Count files without runs
    orphan_count = len(find_orphan_files(session))

    # Count measurements without run_id
    measurements_without_run = session.query(func.count(Measurement.id)).filter(
        Measurement.run_id.is_(None),
        Measurement.file_id.isnot(None)
    ).scalar()

    # Total runs
    total_runs = session.query(func.count(Run.id)).scalar()

    # Total data sources
    total_data_sources = session.query(func.count(DataSource.id)).scalar()

    return {
        'orphan_files': orphan_count,
        'measurements_without_run': measurements_without_run,
        'total_runs': total_runs,
        'total_data_sources': total_data_sources,
    }


def main():
    """Backfill run and data source records for legacy uploaded files."""
    parser = argparse.ArgumentParser(
        description='Backfill Run records for legacy uploaded files'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Preview changes without applying them'
    )
    parser.add_argument(
        '--verify-only',
        action='store_true',
        help='Only run verification queries'
    )
    args = parser.parse_args()

    database_url = get_database_url()
    engine = create_engine(database_url)
    SessionLocal = sessionmaker(bind=engine)

    with SessionLocal() as session:
        if args.verify_only:
            logger.info('Running verification queries...')
            stats = run_verification_queries(session)
            logger.info(f"Orphan files (no Run): {stats['orphan_files']}")
            logger.info(
                f"Measurements without run_id: {stats['measurements_without_run']}"
            )
            logger.info(f"Total Runs: {stats['total_runs']}")
            logger.info(f"Total DataSources: {stats['total_data_sources']}")
            return

        if args.dry_run:
            logger.info('DRY RUN - No changes will be made')

        # Find files without runs
        orphan_files = find_orphan_files(session)
        logger.info(f"Found {len(orphan_files)} files without Run records")

        if not orphan_files:
            logger.info('No backfill needed - all files have Run records')
            return

        total_measurements_updated = 0

        for i, uploaded_file in enumerate(orphan_files, 1):
            logger.info(
                f"Processing file {i}/{len(orphan_files)}: "
                f"{uploaded_file.filename} (id={uploaded_file.id})"
            )

            run, data_source = create_run_for_file(
                session, uploaded_file, dry_run=args.dry_run
            )

            if not args.dry_run and run:
                count = update_measurements_for_run(
                    session, uploaded_file.id, run.id, dry_run=args.dry_run
                )
                total_measurements_updated += count
            elif args.dry_run:
                count = update_measurements_for_run(
                    session, uploaded_file.id, 0, dry_run=True
                )
                total_measurements_updated += count

        logger.info('')
        logger.info('=' * 60)
        if args.dry_run:
            logger.info('DRY RUN SUMMARY:')
            logger.info(f"  Would create {len(orphan_files)} Runs")
            logger.info(f"  Would create {len(orphan_files)} DataSources")
            logger.info(f"  Would update {total_measurements_updated} measurements")
        else:
            logger.info('BACKFILL COMPLETE:')
            logger.info(f"  Created {len(orphan_files)} Runs")
            logger.info(f"  Created {len(orphan_files)} DataSources")
            logger.info(f"  Updated {total_measurements_updated} measurements")

        # Run verification
        logger.info('')
        logger.info('Verification:')
        stats = run_verification_queries(session)
        logger.info(f"  Orphan files remaining: {stats['orphan_files']}")
        logger.info(
            f"  Measurements without run_id: {stats['measurements_without_run']}"
        )


if __name__ == '__main__':
    main()
