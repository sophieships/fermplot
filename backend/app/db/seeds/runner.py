"""CLI runner for database seed commands."""

import click
from sqlalchemy.orm import Session

from app.db.seeds.metrics import get_metrics
from app.db.seeds.workspaces import PERSONAS, WORKSPACES, membership_id
from app.models.domain import (
    MeasurementType,
    Role,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)


@click.group()
def cli() -> None:
    """Database seed commands."""


@cli.command()
@click.option("--dry-run", is_flag=True, help="Show what would be created without making changes")
def metrics(dry_run: bool) -> None:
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


@cli.command("development")
@click.option("--dry-run", is_flag=True, help="Show what would be created without making changes")
def development(dry_run: bool) -> None:
    """Seed local workspaces and development personas."""
    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        seed_development(db, dry_run)
    except Exception as e:
        db.rollback()
        click.echo(f"Error seeding development data: {e}", err=True)
        raise SystemExit(1)
    finally:
        db.close()


def _require_seed_identity(
    db: Session,
    model: type[Workspace] | type[User],
    stable_id,
    natural_field,
    natural_value: str,
):
    """Reject natural-key collisions instead of taking over unrelated records."""
    by_id = db.query(model).filter(model.id == stable_id).first()
    by_natural_key = db.query(model).filter(natural_field == natural_value).first()
    if by_id is not None and by_natural_key is not None and by_id.id != by_natural_key.id:
        raise ValueError(f"Seed identity collision for {model.__name__} {natural_value!r}")
    if by_id is None and by_natural_key is not None and by_natural_key.id != stable_id:
        raise ValueError(f"Seed natural key already exists for {model.__name__} {natural_value!r}")
    return by_id


def seed_development(db: Session, dry_run: bool = False) -> None:
    """Upsert deterministic local workspaces, users, roles, and memberships."""
    roles = {role.name: role for role in db.query(Role).all()}
    required_roles = {
        role_name
        for persona in PERSONAS
        for _, role_name in persona.memberships
    } | {role_name for persona in PERSONAS for role_name in persona.platform_roles}
    missing_roles = sorted(required_roles - roles.keys())
    if missing_roles:
        raise ValueError(f"Missing deterministic role rows: {', '.join(missing_roles)}")

    action_count = 0
    for workspace_seed in WORKSPACES:
        workspace = _require_seed_identity(
            db,
            Workspace,
            workspace_seed.id,
            Workspace.slug,
            workspace_seed.slug,
        )
        action = "UPDATE" if workspace else "CREATE"
        click.echo(f"  [{action}] workspace:{workspace_seed.slug}")
        action_count += 1
        if dry_run:
            continue
        if workspace is None:
            workspace = Workspace(id=workspace_seed.id, slug=workspace_seed.slug)
            db.add(workspace)
        workspace.name = workspace_seed.name
        workspace.status = "active"

    if not dry_run:
        db.flush()

    for persona in PERSONAS:
        user = _require_seed_identity(
            db,
            User,
            persona.id,
            User.email,
            persona.email,
        )
        action = "UPDATE" if user else "CREATE"
        click.echo(f"  [{action}] persona:{persona.key}")
        action_count += 1
        if dry_run:
            continue
        if user is None:
            user = User(id=persona.id, email=persona.email)
            db.add(user)
        user.display_name = persona.display_name
        user.is_active = True
        db.flush()

        for workspace_id, role_name in persona.memberships:
            membership = (
                db.query(WorkspaceMembership)
                .filter(
                    WorkspaceMembership.user_id == persona.id,
                    WorkspaceMembership.workspace_id == workspace_id,
                )
                .first()
            )
            if membership is None:
                membership = WorkspaceMembership(
                    id=membership_id(persona.id, workspace_id),
                    user_id=persona.id,
                    workspace_id=workspace_id,
                )
                db.add(membership)
            membership.role_id = roles[role_name].id
            membership.is_active = True

        for role_name in persona.platform_roles:
            assignment = (
                db.query(UserRole)
                .filter(
                    UserRole.user_id == persona.id,
                    UserRole.role_id == roles[role_name].id,
                )
                .first()
            )
            if assignment is None:
                db.add(UserRole(user_id=persona.id, role_id=roles[role_name].id))

    if not dry_run:
        db.commit()
    click.echo(f"\nSummary: {action_count} deterministic records processed")
    if dry_run:
        click.echo("(dry-run mode - no changes made)")


def seed_metrics(db: Session, dry_run: bool = False) -> None:
    """Insert or update metrics with idempotent upsert."""
    created = 0
    updated = 0

    for metric_data in get_metrics():
        code = metric_data["code"]
        existing = db.query(MeasurementType).filter(MeasurementType.code == code).first()

        if existing:
            updated += 1
            action = "UPDATE"
            if not dry_run:
                for key, value in metric_data.items():
                    setattr(existing, key, value)
        else:
            created += 1
            action = "CREATE"
            if not dry_run:
                db.add(MeasurementType(**metric_data))

        click.echo(f"  [{action}] {code}")

    if not dry_run:
        db.commit()

    click.echo(f"\nSummary: {created} created, {updated} updated")
    if dry_run:
        click.echo("(dry-run mode - no changes made)")


if __name__ == "__main__":
    cli()
