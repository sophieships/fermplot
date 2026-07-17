"""Bootstrap or reset one explicit local demo-data workspace."""

from __future__ import annotations

import argparse

from scripts.synth_data.demo_bootstrap import PROFILE_MANIFESTS, bootstrap_profile
from scripts.synth_data.demo_reset import ResetInventory, reset_workspace
from scripts.workspace_cli import resolve_workspace


def _print_inventory(inventory: ResetInventory, *, prefix: str) -> None:
    print(f"{prefix} workspace {inventory.workspace_slug} ({inventory.workspace_id})")
    for name, count in inventory.counts.items():
        print(f"  {name}: {count}")
    print(f"  preserved memberships: {inventory.membership_count}")
    print(f"  preserved audit rows: {inventory.audit_count}")


def main() -> None:
    """Run an explicit bootstrap or confirmed reset."""
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    bootstrap = subparsers.add_parser("bootstrap")
    bootstrap.add_argument(
        "--profile",
        choices=tuple(PROFILE_MANIFESTS),
        required=True,
    )
    bootstrap.add_argument("--workspace", required=True)
    bootstrap.add_argument("--actor", required=True)
    bootstrap.add_argument("--timezone", default="America/Los_Angeles")
    bootstrap.add_argument("--dry-run", action="store_true")

    reset = subparsers.add_parser("reset")
    reset.add_argument("--workspace", required=True)
    reset.add_argument("--confirm")
    reset.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        workspace = resolve_workspace(db, args.workspace)
        if args.command == "bootstrap":
            summary = bootstrap_profile(
                db,
                profile=args.profile,
                workspace=workspace,
                actor=args.actor,
                timezone_name=args.timezone,
                dry_run=args.dry_run,
            )
            if summary is not None:
                verb = "validated" if args.dry_run else "loaded"
                print(
                    f"{verb} {summary.corpus_name}: created={summary.created} "
                    f"adopted={summary.adopted} skipped={summary.skipped} "
                    f"failed={summary.failed} expected={summary.expected} "
                    f"expected_measurements={summary.expected_measurements} "
                    f"generator_revision={summary.generator_revision} "
                    f"corpus_fingerprint={summary.corpus_fingerprint}"
                )
                if summary.errors:
                    raise SystemExit(1)
        else:
            inventory = reset_workspace(
                db,
                workspace=workspace,
                confirmation=args.confirm,
                dry_run=args.dry_run,
            )
            _print_inventory(
                inventory,
                prefix="would reset" if args.dry_run else "reset",
            )
            if inventory.cleanup_errors:
                for error in inventory.cleanup_errors:
                    print(f"  cleanup error: {error}")
                raise SystemExit(1)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
