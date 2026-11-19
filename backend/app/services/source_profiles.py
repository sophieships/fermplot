"""Source profiles: what a workspace reads of them, the commands that revise and decide them."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.clock import transaction_time
from app.core.commands import assert_record_revision
from app.core.digests import UTF8_COMPACT, canonical_bytes
from app.core.layout_profile.fingerprint import fingerprint
from app.core.layout_profile.grammar import LayoutProfile, parse_profile
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.listing import keyset_page
from app.kernel.refusals import NotVisible, Refusal, RefusalKind
from app.models.domain import (
    AuditAction,
    DataSource,
    SourceProfile,
    SourceProfileRevision,
    SourceProfileRevisionState,
    StagedSourceFile,
    TargetType,
)
from app.schemas.auth import Principal
from app.schemas.source_files import SourceFileRefusalRead
from app.schemas.source_profiles import (
    SourceProfileApproval,
    SourceProfilePage,
    SourceProfileRead,
    SourceProfileRevisionEntry,
    SourceProfileRevisionRead,
    SourceProfileRevisionSummary,
    SourceProfileSummary,
)
from app.services.audit import log_event
from app.services.channel_rules import Rules, refuse_stale, revision_rules, rules_document
from app.services.command_receipts import CommandContext, CommandResult
from app.services.source_file_preview import admit_preview, read_staged_file
from app.services.staged_source_files import visible_staged_file

PROFILE_KIND = "source_profile"
REVISION_KIND = "source_profile_revision"
_PROPOSED = SourceProfileRevisionState.PROPOSED
_APPROVED = SourceProfileRevisionState.APPROVED
_REJECTED = SourceProfileRevisionState.REJECTED


@dataclass(frozen=True)
class Example:
    """What a layout reads from an example file: its checksum, zone, digest and refusal.

    ``layout_signature`` is the signature of the table the layout found, absent when it
    could not read the file.
    """

    sha256: str
    timezone: str | None
    preview_digest: str | None
    refusal: SourceFileRefusalRead | None
    layout_signature: dict[str, Any] | None = None


def _body(layout: LayoutProfile, rules: Rules) -> str:
    body: dict[str, Any] = {"layout": layout.model_dump(mode="json")}
    if rules:
        body["channels"] = rules_document(rules)
    return canonical_bytes(body, UTF8_COMPACT).decode()


def revision_layout(revision: SourceProfileRevision) -> LayoutProfile:
    """Return the layout profile a revision's body holds."""
    return parse_profile(canonical_bytes(json.loads(revision.body)["layout"], UTF8_COMPACT))


def _live(profile: SourceProfile) -> None:
    if profile.retired_at is not None:
        raise Refusal(RefusalKind.CONFLICT, "source_profile_retired")


def _proposed(revision: SourceProfileRevision) -> None:
    if revision.state != _PROPOSED:
        raise Refusal(RefusalKind.CONFLICT, "source_profile_revision_decided", state=revision.state)


def require_session_credential(actor: Principal) -> None:
    """Refuse an approver that is not a person on their own session.

    Raises:
        Refusal: ``403 session_credential_required`` for a service principal, an API key
            or a delegated credential, whatever role its membership carries.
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


def approved_layout(
    db: Session, workspace_id: UUID, revision_id: UUID, *, hold: bool = False
) -> LayoutProfile:
    """Return the layout of the revision :func:`approved_revision` returns."""
    return revision_layout(approved_revision(db, workspace_id, revision_id, hold=hold))


def read_example(
    db: Session,
    row: StagedSourceFile,
    storage_root: Path,
    layout: LayoutProfile,
    timezone: str | None,
    rules: Rules,
) -> Example:
    """Preview a staged example file under a layout and channel rules, writing nothing.

    A layout the preview cannot read the file under comes back with its refusal and no
    digest; one ingestion would refuse comes back with both.

    Raises:
        NotVisible: The staged file's bytes are gone.
        Refusal: ``413 preview_bound_exceeded`` for a file over a preview bound.
    """
    try:
        admit_preview(row, layout)
    except LayoutRefusal as exc:
        refusal = SourceFileRefusalRead(code=exc.code, message=str(exc), context=dict(exc.context))
        return Example(row.sha256, timezone, None, refusal)
    try:
        read = read_staged_file(db, row, storage_root / row.file_path, layout, timezone, rules)
    except FileNotFoundError as exc:
        raise NotVisible() from exc
    preview = read.preview
    return Example(
        row.sha256, timezone, preview.preview_digest, preview.refusal, read.layout_signature
    )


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
    storage_root: Path,
) -> None:
    """Refuse an approval before its command, previewing the example file again.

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
    rules = revision_rules(revision)
    refuse_stale(db, rules)
    row = visible_staged_file(db, workspace_id, approval.source_file_id)
    if row.sha256 != revision.example_sha256:
        raise Refusal(
            RefusalKind.CONFLICT,
            "source_profile_example_mismatch",
            example_sha256=revision.example_sha256,
        )
    example = read_example(
        db, row, storage_root, revision_layout(revision), revision.example_timezone, rules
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
    db: Session, context: CommandContext, profile_id: UUID, action: AuditAction, after: dict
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
    context: CommandContext,
    profile_id: UUID,
    number: int,
    layout: LayoutProfile,
    rules: Rules,
    example: Example,
) -> SourceProfileRevision:
    revision = SourceProfileRevision(
        workspace_id=context.workspace_id,
        profile_id=profile_id,
        revision_number=number,
        body=_body(layout, rules),
        proposed_by=context.audit.actor_name,
        example_sha256=example.sha256,
        example_timezone=example.timezone,
        preview_digest=example.preview_digest,
        layout_signature=example.layout_signature,
        layout_fingerprint=(
            None if example.layout_signature is None else fingerprint(example.layout_signature)
        ),
    )
    db.add(revision)
    db.flush()
    return revision


def _proposal_audit(revision: SourceProfileRevision) -> dict:
    return {
        "revision_id": str(revision.id),
        "revision_number": revision.revision_number,
        "state": _PROPOSED.value,
        "example_sha256": revision.example_sha256,
        "preview_digest": revision.preview_digest,
    }


def create_profile(
    db: Session,
    context: CommandContext,
    name: str,
    layout: LayoutProfile,
    rules: Rules,
    example: Example,
) -> CommandResult:
    """Stage a new profile under its unique name, with its first revision proposed.

    Raises:
        Refusal: ``409 source_profile_name_taken`` when the workspace has a profile so named.
    """
    profile_id = db.scalar(
        insert(SourceProfile)
        .values(workspace_id=context.workspace_id, name=name, created_by=context.audit.actor_name)
        .on_conflict_do_nothing(constraint="uq_source_profiles_workspace_name")
        .returning(SourceProfile.id)
    )
    if profile_id is None:
        raise Refusal(RefusalKind.CONFLICT, "source_profile_name_taken")
    revision = _propose(db, context, profile_id, 1, layout, rules, example)
    _audit(db, context, profile_id, AuditAction.CREATE, {"name": name, **_proposal_audit(revision)})
    return CommandResult(201, PROFILE_KIND, profile_id, 1, None)


def propose_revision(
    db: Session,
    context: CommandContext,
    profile_id: UUID,
    layout: LayoutProfile,
    rules: Rules,
    example: Example,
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
    revision = _propose(db, context, profile.id, (latest or 0) + 1, layout, rules, example)
    profile.record_revision += 1
    _audit(db, context, profile.id, AuditAction.UPDATE, _proposal_audit(revision))
    return CommandResult(201, REVISION_KIND, revision.id, profile.record_revision, None)


def decide_revision(
    db: Session,
    context: CommandContext,
    profile_id: UUID,
    revision_id: UUID,
    approved_digest: str | None,
) -> CommandResult:
    """Stage the one decision of a proposed revision: approved with a digest, else rejected.

    An approval refuses any principal not on a session, and channel rules with a stale
    pin, again inside the command.
    """
    if approved_digest is not None:
        require_session_credential(context.actor)
    profile = visible_profile(db, context.workspace_id, profile_id, lock=True)
    revision = visible_revision(db, context.workspace_id, profile_id, revision_id, lock=True)
    _live(profile)
    _proposed(revision)
    if approved_digest is not None:
        refuse_stale(db, revision_rules(revision))
    revision.state = _REJECTED if approved_digest is None else _APPROVED
    revision.decided_by = context.audit.actor_name
    revision.decided_at = transaction_time()
    revision.approved_preview_digest = approved_digest
    profile.record_revision += 1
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
    return CommandResult(200, REVISION_KIND, revision.id, profile.record_revision, None)


def retire_profile(db: Session, context: CommandContext, profile_id: UUID) -> CommandResult:
    """Stage the retirement of a live profile, after which it takes no revision or decision."""
    profile = visible_profile(db, context.workspace_id, profile_id, lock=True)
    _live(profile)
    profile.retired_at = transaction_time()
    profile.record_revision += 1
    _audit(db, context, profile.id, AuditAction.UPDATE, {"retired": True})
    return CommandResult(200, PROFILE_KIND, profile.id, profile.record_revision, None)


def _summary(profile: SourceProfile, latest: UUID | None) -> SourceProfileSummary:
    return SourceProfileSummary(
        id=profile.id,
        name=profile.name,
        record_revision=profile.record_revision,
        created_by=profile.created_by,
        created_at=profile.created_at,
        retired_at=profile.retired_at,
        latest_approved_revision_id=latest,
    )


def read_profiles(
    db: Session, workspace_id: UUID, *, limit: int, cursor: str | None
) -> SourceProfilePage:
    """List the workspace's profiles newest first behind a scoped cursor."""
    rows, next_cursor = keyset_page(
        db,
        select(SourceProfile).where(SourceProfile.workspace_id == workspace_id),
        scope=f"source_profiles:{workspace_id}",
        cursor=cursor,
        limit=limit,
        moment=SourceProfile.created_at,
        identity=SourceProfile.id,
    )
    latest = {
        profile_id: revision_id
        for profile_id, revision_id in db.execute(
            select(SourceProfileRevision.profile_id, SourceProfileRevision.id)
            .where(
                SourceProfileRevision.profile_id.in_([row.id for row in rows]),
                SourceProfileRevision.state == _APPROVED,
            )
            .order_by(
                SourceProfileRevision.profile_id, SourceProfileRevision.revision_number.desc()
            )
            .distinct(SourceProfileRevision.profile_id)
        ).all()
    }
    return SourceProfilePage(
        items=[_summary(row, latest.get(row.id)) for row in rows], next_cursor=next_cursor
    )


def read_profile(db: Session, workspace_id: UUID, profile_id: UUID) -> SourceProfileRead:
    """Read one profile with every revision, newest first."""
    profile = visible_profile(db, workspace_id, profile_id)
    revisions = db.scalars(
        select(SourceProfileRevision)
        .where(SourceProfileRevision.profile_id == profile.id)
        .order_by(SourceProfileRevision.revision_number.desc())
    ).all()
    latest = next((row.id for row in revisions if row.state == _APPROVED), None)
    counts = dict(
        db.execute(
            select(DataSource.source_profile_revision_id, func.count())
            .where(
                DataSource.workspace_id == workspace_id,
                DataSource.source_profile_revision_id.in_([row.id for row in revisions]),
            )
            .group_by(DataSource.source_profile_revision_id)
        )
        .tuples()
        .all()
    )
    return SourceProfileRead(
        **_summary(profile, latest).model_dump(),
        revisions=[
            SourceProfileRevisionEntry(
                **SourceProfileRevisionSummary.model_validate(row).model_dump(),
                source_count=counts.get(row.id, 0),
            )
            for row in revisions
        ],
    )


def read_revision(
    db: Session, workspace_id: UUID, profile_id: UUID, revision_id: UUID
) -> SourceProfileRevisionRead:
    """Read one revision of the workspace's profile with the layout and rules its body holds."""
    revision = visible_revision(db, workspace_id, profile_id, revision_id)
    return SourceProfileRevisionRead(
        **SourceProfileRevisionSummary.model_validate(revision).model_dump(),
        profile_id=revision.profile_id,
        layout=json.loads(revision.body)["layout"],
        channels=revision_rules(revision),
    )
