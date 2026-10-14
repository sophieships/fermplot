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

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.domain import (
    Artifact,
    Board,
    CorpusLoad,
    CorpusLoadItem,
    Experiment,
    Run,
    ScientificInputManifest,
    Workspace,
    WorkspaceMembership,
)
from app.services.audit_context import AuditContext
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
            f"retiring:      {self.slug} ({self.retired_workspace_id}), "
            f"corpus fingerprint {self.old_fingerprint}",
            f"retired as:    {self.retired_slug} {self.retired_name!r}, status archived",
            f"kept there:    {held}",
            f"members moved: {self.memberships:,}",
            f"replacement:   {self.slug} {self.name!r} {replacement}",
        ]


def _count(db: Session, statement) -> int:
    return db.scalar(select(func.count()).select_from(statement.subquery())) or 0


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
    ``<slug>-retired-<YYYYMMDD>`` and archived, a new active workspace takes its slug
    and name, every active membership is copied to it and deactivated on the old one,
    and the deployment's default retained allowance is granted to it.

    Raises:
        CorpusReplacementRefused: If the workspace holds runs outside its corpus
            ledgers, boards or artifacts and ``retire_user_content`` is not set, or the
            dated slug is taken.
    """
    locked = db.scalar(select(Workspace).where(Workspace.id == workspace.id).with_for_update())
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

    retired_slug = f"{locked.slug}-retired-{today:%Y%m%d}"
    if db.scalar(select(Workspace.id).where(Workspace.slug == retired_slug)) is not None:
        db.rollback()
        raise CorpusReplacementRefused(
            f"A workspace already has the slug {retired_slug!r}; one corpus replacement "
            "per workspace per day."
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
        retired_name=f"{locked.name} (retired {today.isoformat()})",
        old_fingerprint=ledger.corpus_fingerprint,
        counts=counts,
        memberships=len(memberships),
        replacement_workspace_id=None,
    )
    if dry_run:
        db.rollback()
        return retirement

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
    grant_default_workspace_budget(
        db, AuditContext(actor_name=actor, source="system"), replacement.id
    )
    db.commit()
    return WorkspaceRetirement(
        **{**retirement.__dict__, "replacement_workspace_id": replacement.id}
    )
