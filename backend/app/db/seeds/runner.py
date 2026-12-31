"""CLI runner for database seed commands."""

import os
from uuid import UUID

import click
from sqlalchemy import select
from sqlalchemy.orm import InstrumentedAttribute, Session

from app.db.seeds.metrics import get_metrics
from app.db.seeds.species import seed_species
from app.db.seeds.starter import seed_approvals, starter_storage
from app.db.seeds.workspaces import PERSONAS, WORKSPACES, PersonaSeed, membership_id
from app.models.domain import (
    MeasurementType,
    Role,
    Unit,
    User,
    UserRole,
    Workspace,
    WorkspaceMembership,
)
from app.services.scientific_catalog import stale_observation_count


@click.group()
def cli() -> None:
    """Database seed commands."""


@cli.command()
@click.option("--dry-run", is_flag=True, help="Show what would be created without making changes")
@click.option("--starter", is_flag=True, help="Install release approvals on the first seed")
def metrics(dry_run: bool, starter: bool) -> None:
    """Seed the species catalogue and the common bioprocess metrics."""
    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        seed_metrics(db, dry_run, starter=starter)
    except Exception as e:  # CLI boundary: roll back, report, exit 1
        db.rollback()
        click.echo(f"Error seeding metrics: {e}", err=True)
        raise SystemExit(1) from e
    finally:
        db.close()


@cli.command("stale-count")
def stale_count() -> None:
    """Report stored points with stale unit evidence outside archived workspaces."""
    from app.db.database import SessionLocal

    with SessionLocal() as db:
        count = stale_observation_count(db)
    click.echo(
        f"{count} stale observations outside archived workspaces: see "
        'docs/ops/scientific-readiness.md "Superseded evidence restamp".'
    )


@cli.command("development")
@click.option("--dry-run", is_flag=True, help="Show what would be created without making changes")
def development(dry_run: bool) -> None:
    """Seed local workspaces and development personas."""
    from app.db.database import SessionLocal

    db = SessionLocal()
    try:
        seed_development(db, dry_run)
    except Exception as e:  # CLI boundary: roll back, report, exit 1
        db.rollback()
        click.echo(f"Error seeding development data: {e}", err=True)
        raise SystemExit(1) from e
    finally:
        db.close()


def _require_seed_identity[Model: (Workspace, User)](
    db: Session,
    model: type[Model],
    stable_id: UUID,
    natural_field: InstrumentedAttribute[str],
    natural_value: str,
) -> Model | None:
    """Reject natural-key collisions instead of taking over unrelated records."""
    by_id = db.query(model).filter(model.id == stable_id).first()
    by_natural_key = db.query(model).filter(natural_field == natural_value).first()
    if by_id is not None and getattr(by_id, natural_field.key) != natural_value:
        raise ValueError(f"Seed stable ID collision for {model.__name__} {stable_id}")
    if by_natural_key is not None and by_natural_key.id != stable_id:
        raise ValueError(f"Seed natural key already exists for {model.__name__} {natural_value!r}")
    if by_id is not None and by_natural_key is not None and by_id.id != by_natural_key.id:
        raise ValueError(f"Seed identity collision for {model.__name__} {natural_value!r}")
    return by_id or by_natural_key


def _reconcile_persona_memberships(
    db: Session,
    persona: PersonaSeed,
    roles: dict[str, Role],
    *,
    dry_run: bool,
) -> None:
    """Converge a reserved persona to its exact workspace memberships."""
    expected = {
        workspace_id: (membership_id(persona.id, workspace_id), role_name)
        for workspace_id, role_name in persona.memberships
    }
    existing_memberships = (
        db.query(WorkspaceMembership).filter(WorkspaceMembership.user_id == persona.id).all()
    )
    existing_by_workspace = {
        membership.workspace_id: membership for membership in existing_memberships
    }

    for workspace_id, (stable_id, role_name) in expected.items():
        membership = existing_by_workspace.get(workspace_id)
        by_stable_id = (
            db.query(WorkspaceMembership).filter(WorkspaceMembership.id == stable_id).first()
        )
        if membership is not None and membership.id != stable_id:
            raise ValueError(
                f"Seed membership ID collision for persona {persona.key!r} "
                f"and workspace {workspace_id}"
            )
        if by_stable_id is not None and (
            by_stable_id.user_id != persona.id
            or by_stable_id.workspace_id != workspace_id
            or by_stable_id.service_principal_id is not None
        ):
            raise ValueError(f"Seed stable membership ID collision for {stable_id}")
        if dry_run:
            continue
        if membership is None:
            membership = WorkspaceMembership(
                id=stable_id,
                user_id=persona.id,
                workspace_id=workspace_id,
            )
            db.add(membership)
        membership.role_id = roles[role_name].id
        membership.is_active = True

    for membership in existing_memberships:
        if membership.workspace_id not in expected and not dry_run:
            db.delete(membership)


def _preflight_membership_identities(db: Session) -> None:
    """Reject every reserved membership-ID collision before seed mutation."""
    for persona in PERSONAS:
        for workspace_id, _ in persona.memberships:
            stable_id = membership_id(persona.id, workspace_id)
            existing = (
                db.query(WorkspaceMembership).filter(WorkspaceMembership.id == stable_id).first()
            )
            if existing is not None and (
                existing.user_id != persona.id
                or existing.workspace_id != workspace_id
                or existing.service_principal_id is not None
            ):
                raise ValueError(f"Seed stable membership ID collision for {stable_id}")


def _reconcile_persona_platform_roles(
    db: Session,
    persona: PersonaSeed,
    roles: dict[str, Role],
    *,
    dry_run: bool,
) -> None:
    """Converge a reserved persona to its exact platform roles."""
    expected_role_ids = {roles[role_name].id for role_name in persona.platform_roles}
    assignments = db.query(UserRole).filter(UserRole.user_id == persona.id).all()
    assignments_by_role = {assignment.role_id: assignment for assignment in assignments}

    if not dry_run:
        for assignment in assignments:
            if assignment.role_id not in expected_role_ids:
                db.delete(assignment)
        for role_id in expected_role_ids - assignments_by_role.keys():
            db.add(UserRole(user_id=persona.id, role_id=role_id))


def seed_development(db: Session, dry_run: bool = False) -> None:
    """Upsert deterministic local workspaces, users, roles, and memberships."""
    if os.getenv("ENV") != "development":
        raise RuntimeError("Development seeds require ENV=development")

    roles = {role.name: role for role in db.query(Role).all()}
    required_roles = {role_name for persona in PERSONAS for _, role_name in persona.memberships} | {
        role_name for persona in PERSONAS for role_name in persona.platform_roles
    }
    missing_roles = sorted(required_roles - roles.keys())
    if missing_roles:
        raise ValueError(f"Missing deterministic role rows: {', '.join(missing_roles)}")
    _preflight_membership_identities(db)

    action_count = 0
    created_workspaces = []
    for workspace_seed in WORKSPACES:
        workspace = _require_seed_identity(
            db,
            Workspace,
            workspace_seed.id,
            Workspace.slug,
            workspace_seed.slug,
        )
        action = "UPDATE" if workspace is not None else "CREATE"
        click.echo(f"  [{action}] workspace:{workspace_seed.slug}")
        action_count += 1
        if dry_run:
            continue
        if workspace is None:
            workspace = Workspace(id=workspace_seed.id, slug=workspace_seed.slug)
            db.add(workspace)
            created_workspaces.append(workspace_seed.id)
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
        action = "UPDATE" if user is not None else "CREATE"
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

        _reconcile_persona_memberships(db, persona, roles, dry_run=dry_run)
        _reconcile_persona_platform_roles(db, persona, roles, dry_run=dry_run)

    if not dry_run:
        with starter_storage(db, created_workspaces):
            db.commit()
    click.echo(f"\nSummary: {action_count} deterministic records processed")
    if dry_run:
        click.echo("(dry-run mode - no changes made)")


def seed_metrics(db: Session, dry_run: bool = False, *, starter: bool = False) -> None:
    """Insert the seeded species, then the seeded metrics, that are missing.

    Every existing species and metric is left unchanged.
    """
    seed_species(db, dry_run)
    existing = set(db.scalars(select(MeasurementType.code)))
    created = kept = 0

    for metric_data in get_metrics():
        code = metric_data["code"]
        if code in existing:
            kept += 1
            continue
        created += 1
        click.echo(f"  [CREATE] {code}")
        if not dry_run:
            metric = MeasurementType(**metric_data)
            if code == "airflow_vvm":
                unit = db.scalar(select(Unit).where(Unit.symbol == "vvm"))
                if unit is None:
                    unit = Unit(
                        symbol="vvm",
                        name="Air volumes per working volume per minute",
                        unit_type="volumetric_aeration",
                    )
                    db.add(unit)
                    db.flush()
                if unit.base_unit_id is not None:
                    raise ValueError("The vvm unit must be independent of volumetric flow")
                metric.default_unit_id = unit.id
            db.add(metric)

    if not dry_run:
        if starter and not kept:
            db.flush()
            seed_approvals(db)
        db.commit()

    click.echo(f"\nSummary: {created} created, {kept} already present and left unchanged")
    if dry_run:
        click.echo("(dry-run mode - no changes made)")


if __name__ == "__main__":
    cli()
