"""Source profile lookup and the commands that revise and decide profiles."""

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.auth import assert_record_revision
from app.core.clock import transaction_time
from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile import (
    LayoutProfile,
    LayoutRefusal,
    fingerprint_layout,
    read_file,
    unreviewed_quality,
)
from app.core.sample_order import SampleOrder
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    SourceProfile,
    SourceProfileRevision,
    SourceProfileRevisionState,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.source_profiles import SourceProfileApproval
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.channel_rules import Rules, refuse_stale, revision_rules, rules_document
from app.services.command_receipts import CommandContext, CommandResult
from app.services.scientific_catalog import locked_catalog_epoch, read_catalog_epoch
from app.services.source_profile_examples import Example, read_example
from app.services.source_profile_names import available_name
from app.services.source_profile_tables import (
    queue_approved_tables,
    requires_series_review,
    revision_layout,
    unreviewed_block,
)
from app.services.staged_source_files import visible_staged_file

PROFILE_KIND = "source_profile"
REVISION_KIND = "source_profile_revision"
_PROPOSED = SourceProfileRevisionState.PROPOSED
_APPROVED = SourceProfileRevisionState.APPROVED
_REJECTED = SourceProfileRevisionState.REJECTED


def _body(layout: LayoutProfile, rules: Rules, sample_order: SampleOrder | None) -> str:
    body: dict[str, Any] = {"layout": layout.model_dump(mode="json")}
    if rules:
        body["channels"] = rules_document(rules)
    if sample_order is not None:
        body["sample_order"] = sample_order.value
    return canonical_bytes(body, UTF8_COMPACT).decode()


def revision_sample_order(revision: SourceProfileRevision) -> SampleOrder | None:
    """Return the revision's declared sample order, when present."""
    value = json.loads(revision.body).get("sample_order")
    return None if value is None else SampleOrder(value)


def _live(profile: SourceProfile) -> None:
    if profile.retired_at is not None:
        raise Refusal(RefusalKind.CONFLICT, "source_profile_retired")


def _proposed(revision: SourceProfileRevision) -> None:
    if revision.state != _PROPOSED:
        raise Refusal(RefusalKind.CONFLICT, "source_profile_revision_decided", state=revision.state)


def require_session_credential(actor: Principal) -> None:
    """Require a human session or a development persona.

    Raises:
        Refusal: ``403 session_credential_required`` for any other actor.
    """
    # A null credential is the development persona, which exists only with auth disabled.
    if actor.principal_type != "user" or actor.credential_type not in (None, "session"):
        raise Refusal(RefusalKind.FORBIDDEN, "session_credential_required")


def visible_profile(
    db: Session, workspace_id: UUID, profile_id: UUID, *, lock: bool = False
) -> SourceProfile:
    """Return the workspace's profile, locked for update when asked, or refuse it as hidden."""
    statement = select(SourceProfile).where(
        SourceProfile.id == profile_id, SourceProfile.workspace_id == workspace_id
    )
    row = db.scalar(statement.with_for_update() if lock else statement)
    if row is None:
        raise NotVisible()
    return row


def visible_revision(
    db: Session, workspace_id: UUID, profile_id: UUID, revision_id: UUID, *, lock: bool = False
) -> SourceProfileRevision:
    """Return one revision of the workspace's profile, or refuse it as hidden."""
    statement = select(SourceProfileRevision).where(
        SourceProfileRevision.id == revision_id,
        SourceProfileRevision.profile_id == profile_id,
        SourceProfileRevision.workspace_id == workspace_id,
    )
    row = db.scalar(statement.with_for_update() if lock else statement)
    if row is None:
        raise NotVisible()
    return row


def workspace_revision(db: Session, workspace_id: UUID, revision_id: UUID) -> SourceProfileRevision:
    """Return a revision of the workspace in any state, or refuse it as hidden."""
    row = db.scalar(
        select(SourceProfileRevision).where(
            SourceProfileRevision.id == revision_id,
            SourceProfileRevision.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise NotVisible()
    return row


def approved_revision(
    db: Session, workspace_id: UUID, revision_id: UUID, *, hold: bool = False
) -> SourceProfileRevision:
    """Return an approved revision of a live profile in the workspace, with no stale rule.

    ``hold`` share-locks the profile, so it cannot be retired before the caller commits.

    Raises:
        NotVisible: No revision in the workspace has this id.
        Refusal: ``409 source_profile_retired``, ``409
            source_profile_revision_not_approved`` with the revision's state, or ``409
            source_profile_rules_stale`` listing each channel rule with a stale pin.
    """
    statement = (
        select(SourceProfileRevision, SourceProfile)
        .join(SourceProfile, SourceProfile.id == SourceProfileRevision.profile_id)
        .where(
            SourceProfileRevision.id == revision_id,
            SourceProfileRevision.workspace_id == workspace_id,
        )
    )
    found = db.execute(
        statement.with_for_update(read=True, of=SourceProfile) if hold else statement
    ).one_or_none()
    if found is None:
        raise NotVisible()
    revision, profile = found
    _live(profile)
    if revision.state != _APPROVED:
        raise Refusal(
            RefusalKind.CONFLICT, "source_profile_revision_not_approved", state=revision.state
        )
    refuse_stale(db, revision_rules(revision))
    return revision


def check_upload_revision(
    db: Session,
    workspace_id: UUID,
    revision_id: UUID,
    checksum: str,
    path: Path,
    *,
    split_series: set[str] | None = None,
) -> SourceProfileRevision:
    """Check the uploaded bytes against a live approval and hold it through publication."""
    revision = approved_revision(db, workspace_id, revision_id, hold=True)
    layout = revision_layout(revision)
    review = split_series is not None and unreviewed_block(layout, split_series)
    if revision.example_sha256 != checksum and not review:
        try:
            review = requires_series_review(layout) or unreviewed_quality(
                layout, read_file(path.read_bytes(), layout)
            )
        except LayoutRefusal:
            # Let ingestion report the precise refusal under the approved layout.
            return revision
    if review:
        raise Refusal(
            RefusalKind.CONFLICT,
            "source_profile_series_review_required",
            message="Review the selected columns and approve a revision for this file.",
        )
    return revision


def check_proposal(
    db: Session, workspace_id: UUID, profile_id: UUID, precondition: str | None
) -> None:
    """Refuse a proposal before its command: a hidden or retired profile, or a stale ETag.

    Raises:
        NotVisible: The profile is not in the workspace.
        Refusal: ``409 source_profile_retired``, ``428`` without ``If-Match``, or ``412``
            when it names a record revision that is not the current one.
    """
    profile = visible_profile(db, workspace_id, profile_id)
    _live(profile)
    assert_record_revision(PROFILE_KIND, profile.id, profile.record_revision, precondition)


def check_approval(
    db: Session,
    actor: Principal,
    workspace_id: UUID,
    profile_id: UUID,
    revision_id: UUID,
    approval: SourceProfileApproval,
) -> int:
    """Validate the approval preview before the command and return its catalog epoch.

    The approval is refused for a principal not on a session, a decided revision, a
    retired profile, channel rules with a stale pin, a staged file whose bytes are not the
    example's, a preview whose digest differs from the one the approver saw, and a preview
    that carries a refusal.

    Raises:
        NotVisible: The revision or the staged file is not in the workspace.
        Refusal: The coded refusal of each case above.
    """
    revision = visible_revision(db, workspace_id, profile_id, revision_id)
    require_session_credential(actor)
    _live(visible_profile(db, workspace_id, profile_id))
    _proposed(revision)
    preview_epoch = read_catalog_epoch(db)
    rules = revision_rules(revision)
    refuse_stale(db, rules)
    _check_approval_preview(db, revision, approval, actor, rules)
    return preview_epoch


def _check_approval_preview(
    db: Session,
    revision: SourceProfileRevision,
    approval: SourceProfileApproval,
    actor: Principal,
    rules: Rules,
) -> None:
    row = visible_staged_file(db, revision.workspace_id, approval.source_file_id)
    if row.sha256 != revision.example_sha256:
        raise Refusal(
            RefusalKind.CONFLICT,
            "source_profile_example_mismatch",
            example_sha256=revision.example_sha256,
        )
    example = read_example(
        db, row, actor, revision_layout(revision), revision.example_timezone, rules
    )
    if example.preview_digest is not None and example.preview_digest != approval.preview_digest:
        raise Refusal(RefusalKind.CONFLICT, "preview_digest_mismatch")
    if example.refusal is not None:
        raise Refusal(
            RefusalKind.CONFLICT,
            "source_profile_preview_refused",
            refusal=example.refusal.model_dump(mode="json"),
        )


def _audit(
    db: Session,
    context: CommandContext,
    profile_id: UUID,
    action: AuditAction,
    after: dict[str, str | int | None],
) -> None:
    log_event(
        db,
        ctx=context.audit,
        action=action,
        target_type=TargetType.SOURCE_PROFILE,
        target_id=str(profile_id),
        after=after,
        workspace_id=context.workspace_id,
        strict=True,
    )


def _propose(
    db: Session,
    workspace_id: UUID,
    audit: AuditContext,
    profile_id: UUID,
    number: int,
    layout: LayoutProfile,
    rules: Rules,
    example: Example,
    sample_order: SampleOrder | None,
) -> SourceProfileRevision:
    revision = SourceProfileRevision(
        workspace_id=workspace_id,
        profile_id=profile_id,
        revision_number=number,
        body=_body(layout, rules, sample_order),
        proposed_by=audit.actor_name,
        example_sha256=example.sha256,
        example_timezone=example.timezone,
        preview_digest=example.preview_digest,
        layout_signature=example.layout_signature,
        layout_fingerprint=(
            None
            if example.layout_signature is None
            else fingerprint_layout(example.layout_signature)
        ),
    )
    db.add(revision)
    db.flush()
    return revision


def _proposal_audit(revision: SourceProfileRevision) -> dict[str, str | int | None]:
    sample_order = revision_sample_order(revision)
    return {
        "revision_id": str(revision.id),
        "revision_number": revision.revision_number,
        "state": _PROPOSED.value,
        "example_sha256": revision.example_sha256,
        "preview_digest": revision.preview_digest,
        **({"sample_order": sample_order.value} if sample_order is not None else {}),
    }


def create_profile(
    db: Session,
    context: CommandContext,
    name: str,
    layout: LayoutProfile,
    rules: Rules,
    example: Example,
    *,
    sample_order: SampleOrder | None = None,
) -> CommandResult:
    """Stage a new profile under its unique name, with its first revision proposed.

    Raises:
        Refusal: ``409 source_profile_name_taken`` when the workspace has a profile so named.
    """
    profile_id = _new_profile_id(db, context.workspace_id, context.audit, name)
    revision = _propose(
        db, context.workspace_id, context.audit, profile_id, 1, layout, rules, example, sample_order
    )
    _audit(db, context, profile_id, AuditAction.CREATE, {"name": name, **_proposal_audit(revision)})
    return CommandResult(201, PROFILE_KIND, profile_id, 1, None)


def _new_profile_id(db: Session, workspace_id: UUID, audit: AuditContext, name: str) -> UUID:
    profile_id = db.scalar(
        insert(SourceProfile)
        .values(workspace_id=workspace_id, name=name, created_by=audit.actor_name)
        .on_conflict_do_nothing(constraint="uq_source_profiles_workspace_name")
        .returning(SourceProfile.id)
    )
    if profile_id is None:
        raise Refusal(
            RefusalKind.CONFLICT,
            "source_profile_name_taken",
            suggested_name=available_name(db, workspace_id, name),
        )
    return profile_id


def _record_decision(
    profile: SourceProfile, revision: SourceProfileRevision, audit: AuditContext, digest: str | None
) -> None:
    revision.state = _REJECTED if digest is None else _APPROVED
    revision.decided_by = audit.actor_name
    revision.decided_at = transaction_time()
    revision.approved_preview_digest = digest
    profile.record_revision += 1


def install_reviewed_profile(
    db: Session,
    *,
    workspace_id: UUID,
    audit: AuditContext,
    name: str,
    layout: LayoutProfile,
    rules: Rules,
    example: Example,
) -> UUID:
    """Register a repository-reviewed layout with evidence from its pinned workbook."""
    if example.refusal is not None or example.preview_digest is None:
        raise ValueError(f"{name}: {example.refusal}")
    refuse_stale(db, rules)
    profile_id = _new_profile_id(db, workspace_id, audit, name)
    revision = _propose(db, workspace_id, audit, profile_id, 1, layout, rules, example, None)
    _record_decision(db.get_one(SourceProfile, profile_id), revision, audit, example.preview_digest)
    log_event(
        db,
        ctx=audit,
        action=AuditAction.REVIEW,
        target_type=TargetType.SOURCE_PROFILE,
        target_id=str(profile_id),
        after={"name": name, **_proposal_audit(revision), "state": revision.state},
        workspace_id=workspace_id,
        strict=True,
    )
    db.flush()
    return revision.id


def propose_revision(
    db: Session,
    context: CommandContext,
    profile_id: UUID,
    layout: LayoutProfile,
    rules: Rules,
    example: Example,
    *,
    sample_order: SampleOrder | None = None,
) -> CommandResult:
    """Stage the next numbered revision of a live profile the ``If-Match`` names."""
    profile = visible_profile(db, context.workspace_id, profile_id, lock=True)
    _live(profile)
    assert_record_revision(
        PROFILE_KIND, profile.id, profile.record_revision, context.request.precondition
    )
    latest = db.scalar(
        select(func.max(SourceProfileRevision.revision_number)).where(
            SourceProfileRevision.profile_id == profile.id
        )
    )
    revision = _propose(
        db,
        context.workspace_id,
        context.audit,
        profile.id,
        (latest or 0) + 1,
        layout,
        rules,
        example,
        sample_order,
    )
    profile.record_revision += 1
    _audit(db, context, profile.id, AuditAction.UPDATE, _proposal_audit(revision))
    return CommandResult(201, REVISION_KIND, revision.id, profile.record_revision, None)


def decide_revision(
    db: Session,
    context: CommandContext,
    profile_id: UUID,
    revision_id: UUID,
    approval: SourceProfileApproval | None,
    *,
    preview_epoch: int | None = None,
) -> CommandResult:
    """Stage the one decision of a proposed revision: approved with a digest, else rejected.

    Approval checks the session credential and rule pins again and refuses the
    digest if the catalog changed since preview validation.
    """
    if approval is not None:
        require_session_credential(context.actor)
    profile = visible_profile(db, context.workspace_id, profile_id, lock=True)
    revision = visible_revision(db, context.workspace_id, profile_id, revision_id, lock=True)
    _live(profile)
    _proposed(revision)
    approval_epoch = None
    if approval is not None:
        newer = select(SourceProfileRevision.id).where(
            SourceProfileRevision.profile_id == profile.id,
            SourceProfileRevision.state == _APPROVED,
            SourceProfileRevision.revision_number > revision.revision_number,
        )
        if db.scalar(newer.exists().select()) is True:
            raise Refusal(RefusalKind.CONFLICT, "source_profile_revision_superseded")
        approval_epoch = read_catalog_epoch(db)
        rules = revision_rules(revision)
        refuse_stale(db, rules)
        if approval_epoch != preview_epoch:
            raise Refusal(RefusalKind.CONFLICT, "preview_digest_mismatch")
        queue_approved_tables(db, context, revision.id)
    approved_digest = approval.preview_digest if approval is not None else None
    _record_decision(profile, revision, context.audit, approved_digest)
    _audit(
        db,
        context,
        profile.id,
        AuditAction.REVIEW,
        {
            "revision_id": str(revision.id),
            "revision_number": revision.revision_number,
            "state": revision.state,
            "approved_preview_digest": approved_digest,
        },
    )
    if approval_epoch is not None and locked_catalog_epoch(db) != approval_epoch:
        raise Refusal(RefusalKind.CONFLICT, "preview_digest_mismatch")
    return CommandResult(200, REVISION_KIND, revision.id, profile.record_revision, None)


def retire_profile(db: Session, context: CommandContext, profile_id: UUID) -> CommandResult:
    """Stage the retirement of a live profile, after which it takes no revision or decision."""
    profile = visible_profile(db, context.workspace_id, profile_id, lock=True)
    _live(profile)
    profile.retired_at = transaction_time()
    profile.record_revision += 1
    _audit(db, context, profile.id, AuditAction.UPDATE, {"retired": True})
    return CommandResult(200, PROFILE_KIND, profile.id, profile.record_revision, None)
