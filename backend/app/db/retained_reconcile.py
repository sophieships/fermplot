"""Report, or with --apply settle, storage reservations whose finish or abandon never ran."""

import argparse
import json
import os
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

from app.db.engines import create_utc_engine
from app.services.retained_scalar_reconcile import reconcile_scalar_reservations
from app.services.retained_storage import reconcile_upload_reservations


def main() -> int:
    """Reconcile stale upload and scalar reservations; a dry run unless --apply is given."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Publish, or remove a row-less writer's files and abandon (default: report only)",
    )
    parser.add_argument("--older-than-hours", type=int, default=24)
    args = parser.parse_args()
    if args.older_than_hours < 1:
        parser.error("--older-than-hours must be at least 1 so open writers are never touched")
    database_url = os.environ.get("MIGRATION_DATABASE_URL")
    if database_url in (None, ""):
        parser.error("MIGRATION_DATABASE_URL is required")
    storage_root = os.environ.get("UPLOAD_STORAGE_DIR")
    if storage_root in (None, "") or not Path(storage_root).is_absolute():
        parser.error("UPLOAD_STORAGE_DIR must be set to the absolute retained root")

    engine = create_utc_engine(database_url)
    try:
        settings = {
            "storage_root": Path(storage_root),
            "older_than": timedelta(hours=args.older_than_hours),
            "apply": args.apply,
        }
        results = [
            *reconcile_upload_reservations(engine, **settings),
            *reconcile_scalar_reservations(engine, **settings),
        ]
    finally:
        engine.dispose()
    counts = {"published": 0, "abandoned": 0, "needs_operator": 0}
    for result in results:
        counts[result.outcome] += 1
    report = {
        "applied": args.apply,
        "older_than_hours": args.older_than_hours,
        "counts": counts,
        "reservations": [asdict(result) for result in results],
    }
    print(json.dumps(report, indent=2, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
