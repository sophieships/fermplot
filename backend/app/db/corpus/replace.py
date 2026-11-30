"""Replace a loaded corpus by retiring its workspace and recreating it under the same slug.

A workspace that has run response recomputes holds retained scientific evidence and
artifact dependencies that the database never lets anyone delete, so a corpus is never
deleted in place. The old workspace keeps every row and file, archived under a dated
slug; a fresh active workspace takes over its slug, name and members, and the new
corpus loads into it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.models.domain import (
    Artifact,
    Board,
    CorpusLoad,
    CorpusLoadItem,
    CredentialRevocationReason,
    Experiment,
    Role,
    Run,
    ScientificInputManifest,
    User,
    Workspace,
    WorkspaceMembership,
)
from app.services.audit_context import AuditContext
from app.services.delegated_credentials import revoke_ended_credentials
from app.services.identity_audit import record_membership_changed
from app.services.retained_storage_operations import grant_default_workspace_budget

ARCHIVED_STATUS = "archived"
ACTIVE_STATUS = "active"


class CorpusReplacementRefused(RuntimeError):
    """Raised when the workspace cannot be retired; nothing has been written."""


@dataclass(frozen=True)
class WorkspaceRetirement:
    """The retirement of one workspace in favour of a fresh one under the same slug."""

    slug: str
    name: str
    retired_workspace_id: UUID
    retired_slug: str
    retired_name: str
    old_fingerprint: str
    counts: dict[str, int]
    memberships: int
    replacement_workspace_id: UUID | None

    def lines(self) -> list[str]:
        """Return the operator-facing plan, one line per fact."""
        held = ", ".join(f"{count:,} {label}" for label, count in self.counts.items())
        replacement = (
            "not created (dry run)"
            if self.replacement_workspace_id is None
            else str(self.replacement_workspace_id)
        )
        return [
            (
                f"retiring:      {self.slug} ({self.retired_workspace_id}), "
                f"corpus fingerprint {self.old_fingerprint}"
            ),
            f"retired as:    {self.retired_slug} {self.retired_name!r}, status archived",
            f"kept there:    {held}",
            f"members moved: {self.memberships:,}",
            f"replacement:   {self.slug} {self.name!r} {replacement}",
        ]


def _count(db: Session, statement: Select[tuple[UUID]]) -> int:
    return db.scalar(select(func.count()).select_from(statement.subquery())) or 0


def _free_retired_identity(db: Session, workspace: Workspace, today: date) -> tuple[str, str]:
    """Return the first free dated slug for retiring ``workspace`` and its matching name."""
    base_slug = f"{workspace.slug}-retired-{today:%Y%m%d}"
    base_name = f"{workspace.name} (retired {today.isoformat()}"
    taken = set(db.scalars(select(Workspace.slug).where(Workspace.slug.startswith(base_slug))))
    if base_slug not in taken:
        return base_slug, f"{base_name})"
    ordinal = 2
    while f"{base_slug}-{ordinal}" in taken:
        ordinal += 1
    return f"{base_slug}-{ordinal}", f"{base_name}, {ordinal})"


def retire_for_replacement(
    db: Session,
    workspace: Workspace,
    *,
    corpus_name: str,
    corpus_fingerprint: str,
    actor: str,
    today: date,
    dry_run: bool = False,
    retire_user_content: bool = False,
) -> WorkspaceRetirement | None:
    """Archive ``workspace`` and create its replacement when it holds a different corpus.

    Returns ``None``, writing nothing, when the workspace has no ledger for
    ``corpus_name`` or the ledger already has ``corpus_fingerprint``: a plain load or
    resume applies. Otherwise, in one transaction, the workspace is renamed to
    ``<slug>-retired-<YYYYMMDD>`` (``-2``, ``-3`` and so on for a later replacement the
    same day) and archived with every credential delegated in it revoked, a new active
    workspace takes its slug and name, every active membership is copied to it and
    deactivated on the old one, and the deployment's default retained allowance is
    granted to it.

    Raises:
        CorpusReplacementRefused: If the workspace holds runs outside its corpus
            ledgers, boards or artifacts and ``retire_user_content`` is not set, another
            replacement already retired it, or its retired slug or name would not fit.
    """
    locked = db.execute(
        select(Workspace)
        .where(Workspace.id == workspace.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    if locked.status != ACTIVE_STATUS:
        db.rollback()
        raise CorpusReplacementRefused(
            f"Workspace {locked.slug!r} is {locked.status}; another replacement retired it."
        )
    ledger = db.scalar(
        select(CorpusLoad).where(
            CorpusLoad.workspace_id == locked.id,
            CorpusLoad.corpus_name == corpus_name,
        )
    )
    if ledger is None or ledger.corpus_fingerprint == corpus_fingerprint:
        db.rollback()
        return None

    corpus_run_ids = select(CorpusLoadItem.run_id).where(
        CorpusLoadItem.workspace_id == locked.id, CorpusLoadItem.run_id.is_not(None)
    )
    user_content = {
        "runs outside a corpus": _count(
            db,
            select(Run.id).where(Run.workspace_id == locked.id, Run.id.not_in(corpus_run_ids)),
        ),
        "boards": _count(db, select(Board.id).where(Board.workspace_id == locked.id)),
        "artifacts": _count(db, select(Artifact.id).where(Artifact.workspace_id == locked.id)),
    }
    counts = {
        "runs": _count(db, select(Run.id).where(Run.workspace_id == locked.id)),
        "experiments": _count(
            db, select(Experiment.id).where(Experiment.workspace_id == locked.id)
        ),
        "scientific input manifests": _count(
            db,
            select(ScientificInputManifest.id).where(
                ScientificInputManifest.workspace_id == locked.id
            ),
        ),
        **user_content,
    }
    held = {label: count for label, count in user_content.items() if count}
    if held and not retire_user_content:
        db.rollback()
        listed = ", ".join(f"{count:,} {label}" for label, count in held.items())
        raise CorpusReplacementRefused(
            f"Workspace {locked.slug!r} holds content no corpus load created ({listed}). "
            "Replacing the corpus archives it with the old workspace, where members can no "
            "longer see it. Pass --retire-user-content to archive it anyway."
        )

    retired_slug, retired_name = _free_retired_identity(db, locked, today)
    if len(retired_slug) > Workspace.slug.type.length or (
        len(retired_name) > Workspace.name.type.length
    ):
        db.rollback()
        raise CorpusReplacementRefused(
            f"The retired slug {retired_slug!r} or name {retired_name!r} is longer than a "
            "workspace allows; shorten the workspace slug or name first."
        )
    memberships = list(
        db.scalars(
            select(WorkspaceMembership)
            .where(
                WorkspaceMembership.workspace_id == locked.id,
                WorkspaceMembership.is_active.is_(True),
            )
            .with_for_update()
        )
    )
    retirement = WorkspaceRetirement(
        slug=locked.slug,
        name=locked.name,
        retired_workspace_id=locked.id,
        retired_slug=retired_slug,
        retired_name=retired_name,
        old_fingerprint=ledger.corpus_fingerprint,
        counts=counts,
        memberships=len(memberships),
        replacement_workspace_id=None,
    )
    if dry_run:
        db.rollback()
        return retirement

    audit = AuditContext(actor_name=actor, source="system")
    revoke_ended_credentials(
        db,
        audit=audit,
        reason=CredentialRevocationReason.WORKSPACE_ARCHIVED,
        workspace_id=locked.id,
    )
    locked.slug = retirement.retired_slug
    locked.name = retirement.retired_name
    locked.status = ARCHIVED_STATUS
    db.flush()
    replacement = Workspace(slug=retirement.slug, name=retirement.name, status=ACTIVE_STATUS)
    db.add(replacement)
    db.flush()
    for membership in memberships:
        db.add(
            WorkspaceMembership(
                workspace_id=replacement.id,
                role_id=membership.role_id,
                user_id=membership.user_id,
                service_principal_id=membership.service_principal_id,
                is_active=True,
            )
        )
        membership.is_active = False
        if membership.user_id is not None:
            _record_moved_membership(db, audit, membership, locked.id, replacement.id)
    grant_default_workspace_budget(db, audit, replacement.id)
    db.commit()
    return WorkspaceRetirement(
        **{**retirement.__dict__, "replacement_workspace_id": replacement.id}
    )


def _record_moved_membership(
    db: Session,
    audit: AuditContext,
    membership: WorkspaceMembership,
    retired_id: UUID,
    replacement_id: UUID,
) -> None:
    """Record one account's move from the retired workspace to its replacement."""
    user = db.get_one(User, membership.user_id)
    role = db.get_one(Role, membership.role_id)
    record_membership_changed(
        db, audit, user, event="membership_revoked", workspace_id=retired_id, role=None, strict=True
    )
    record_membership_changed(
        db,
        audit,
        user,
        event="membership_assigned",
        workspace_id=replacement_id,
        role=role.name,
        strict=True,
    )
