"""Pinning a profiled data source to newer channel rules and reprocessing it under them."""

import json
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.ingestion_queue import refuse_active_generation
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import (
    AcquisitionSourceSegment,
    AuditAction,
    DataSource,
    MetricMapping,
    SourceProfileRevision,
    TargetType,
)
from app.schemas.channel_rules import IgnoreRule
from app.services.audit import log_event
from app.services.channel_rules import revision_rules
from app.services.clock_alignment import visible_data_source
from app.services.command_receipts import CommandContext, CommandResult
from app.services.ingestion_pipeline import KEPT_MAPPING
from app.services.source_profiles import approved_revision
from app.workers.ingestion import enqueue_reprocess_job

APPLY_OPERATION = "data_source.channel_rules.apply"
UNPROFILED = "channel_rules_source_unprofiled"
OTHER_PROFILE = "channel_rules_profile_mismatch"
OTHER_LAYOUT = "channel_rules_layout_mismatch"
NOT_NEWER = "channel_rules_revision_not_newer"
IGNORES_EVERY_CHANNEL = "channel_rules_ignore_every_channel"


def _layout_part(revision: SourceProfileRevision) -> Any:
    return json.loads(revision.body)["layout"]


def _ignores_every_channel(
    db: Session, source: DataSource, revision: SourceProfileRevision
) -> bool:
    rules = revision_rules(revision)
    kept = {
        mapping.column_name: mapping.measurement_type_id is not None
        for mapping in db.scalars(
            select(MetricMapping).where(MetricMapping.data_source_id == source.id, KEPT_MAPPING)
        )
    }
    channels = db.scalars(
        select(AcquisitionSourceSegment.channel_key).where(
            AcquisitionSourceSegment.data_source_id == source.id,
            AcquisitionSourceSegment.channel_kind == "parser_column",
        )
    )
    return not any(
        kept[channel] if channel in kept else not isinstance(rules.get(channel), IgnoreRule)
        for channel in channels
    )


def apply_channel_rules(
    db: Session, context: CommandContext, source_id: UUID, revision_id: UUID
) -> CommandResult:
    """Pin the source to a newer approved revision of its profile and queue a reprocess.

    The revision's layout part must be the one the source was read under, so the source's
    interpretation never changes; the reprocess reads the channel rules from the new pin.

    Raises:
        Refusal: ``409 channel_rules_source_unprofiled`` for a source read under no
            profile, ``409 channel_rules_profile_mismatch`` for a revision of another
            profile, ``409 channel_rules_layout_mismatch`` for another layout, and ``409
            channel_rules_revision_not_newer`` with the pinned revision for one that is
            not newer than it, and ``409 channel_rules_ignore_every_channel`` for one
            whose rules would leave the source no reading.
    """
    source = visible_data_source(db, context.workspace_id, source_id)
    db.refresh(source, with_for_update=True)
    revision = approved_revision(db, context.workspace_id, revision_id, hold=True)
    if source.source_profile_revision_id is None or source.channel_rules_revision_id is None:
        raise Refusal(RefusalKind.CONFLICT, UNPROFILED)
    read = db.get_one(SourceProfileRevision, source.source_profile_revision_id)
    pinned = db.get_one(SourceProfileRevision, source.channel_rules_revision_id)
    if revision.profile_id != read.profile_id:
        raise Refusal(RefusalKind.CONFLICT, OTHER_PROFILE)
    if _layout_part(revision) != _layout_part(read):
        raise Refusal(RefusalKind.CONFLICT, OTHER_LAYOUT)
    if revision.revision_number <= pinned.revision_number:
        raise Refusal(RefusalKind.CONFLICT, NOT_NEWER, channel_rules_revision_id=str(pinned.id))
    if _ignores_every_channel(db, source, revision):
        raise Refusal(RefusalKind.CONFLICT, IGNORES_EVERY_CHANNEL)
    refuse_active_generation(db, source.id)
    source.channel_rules_revision_id = revision.id
    db.flush()
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.UPDATE,
        target_type=TargetType.DATA_SOURCE,
        target_id=str(source.id),
        before={"channel_rules_revision_id": str(pinned.id)},
        after={"channel_rules_revision_id": str(revision.id)},
        workspace_id=context.workspace_id,
        strict=True,
    )
    job = enqueue_reprocess_job(
        db,
        data_source_id=str(source.id),
        actor=context.actor.display_name or str(context.actor.id),
        workspace_id=source.workspace_id,
    )
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.INGESTION_JOB,
        target_id=str(job.id),
        after={"data_source_id": str(source.id), "kind": "reprocess", "status": job.status},
        workspace_id=context.workspace_id,
        strict=True,
    )
    return CommandResult(202, "ingestion_job", job.id, None, None)
