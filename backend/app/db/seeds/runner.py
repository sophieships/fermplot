"""CLI runner for database seed commands."""

import click
from sqlalchemy.orm import Session

from app.db.seeds.metrics import get_metrics
from app.models.domain import MeasurementType


@click.group()
def cli():
    """Database seed commands."""
    pass


@cli.command()
@click.option(
    "--dry-run", is_flag=True, help="Show what would be created without making changes"
)
def metrics(dry_run: bool):
    """Seed common bioprocess metrics."""
    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        seed_metrics(db, dry_run)
    except Exception as e:
        db.rollback()
        click.echo(f"Error seeding metrics: {e}", err=True)
        raise SystemExit(1)
    finally:
        db.close()


def seed_metrics(db: Session, dry_run: bool = False):
    """Insert or update metrics with idempotent upsert."""
    metrics_data = get_metrics()
    created = 0
    updated = 0

    for metric_data in metrics_data:
        code = metric_data["code"]
        existing = db.query(MeasurementType).filter(MeasurementType.code == code).first()

        if existing:
            if not dry_run:
                for key, value in metric_data.items():
                    setattr(existing, key, value)
            updated += 1
            click.echo(f"  [UPDATE] {code}")
        else:
            if not dry_run:
                new_metric = MeasurementType(**metric_data)
                db.add(new_metric)
            created += 1
            click.echo(f"  [CREATE] {code}")

    if not dry_run:
        db.commit()

    click.echo(f"\nSummary: {created} created, {updated} updated")
    if dry_run:
        click.echo("(dry-run mode - no changes made)")


if __name__ == "__main__":
    cli()
