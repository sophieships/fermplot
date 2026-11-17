"""Restamp of stored channel unit evidence recorded under a superseded fingerprint."""

from __future__ import annotations

from collections import Counter
from uuid import UUID

from sqlalchemy import literal, select, tuple_, update
from sqlalchemy.orm import Session

from app.core.ingestion_status import INGESTION_ACTIVE
from app.models.domain import (
    AuditAction,
    DataSource,
    IngestionJob,
    MeasurementChannel,
    MetricMapping,
    Run,
    TargetType,
    Workspace,
)
from app.schemas.catalogue_readiness import PilotCataloguePlan
from app.services.audit import log_event
from app.services.audit_context import AuditContext
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.scientific_catalog import (
    fence_catalog_epoch,
    read_catalog_epoch,
    stale_evidence_condition,
    unit_evidence_fingerprints,
)
from app.services.scientific_readiness import ChannelLineage, ReadinessInventory

RESTAMP_CHANNELS = 100
RESTAMP_POINTS = 100_000


def _text(value: UUID | None) -> str | None:
    return str(value) if value is not None else None


def _unit_never_reported(channel: MeasurementChannel, mapping: MetricMapping | None) -> bool:
    """Whether a channel has no reported, effective or assumed unit."""
    return (
        channel.unit_resolution == "absent"
        and channel.source_unit_id is None
        and channel.unit_id is None
        and mapping is not None
        and not mapping.unit_symbol_raw
    )


def superseded_evidence_reason(
    inventory: ReadinessInventory, lineage: ChannelLineage
) -> str | None:
    """Return why a channel's superseded evidence cannot be restamped, or None if it holds.

    The recorded mapping decision must still describe the channel and the current
    catalogue, and every point's reported value must re-resolve and re-convert to its
    stored value under the approved current units. A channel whose source never
    reported a unit is withheld under every canonical target, so a changed target does
    not change its admission.
    """
    channel = lineage.stored.channel
    approval = inventory.approvals.get(channel.measurement_type_id)
    if approval is None:
        return "outside_approved_pilot"
    metric = inventory.metrics[channel.measurement_type_id]
    evidence = channel.unit_evidence or {}
    unreported = _unit_never_reported(channel, lineage.mapping)
    expected = {
        "schema_version": 1,
        "metric_id": str(channel.measurement_type_id),
        "metric_version": channel.measurement_type_version,
        "source_unit_id": _text(channel.source_unit_id),
        "effective_unit_id": _text(channel.unit_id),
        "unit_resolution": channel.unit_resolution,
    }
    if not unreported:
        expected["canonical_unit_id"] = _text(metric.default_unit_id)
    if any(evidence.get(key) != value for key, value in expected.items()):
        return "unit_evidence_changed"
    if unreported:
        return None
    if not inventory.historical_points(lineage, approval).all():
        return "unit_evidence_changed"
    return None


def restamp_superseded_evidence(
    db: Session,
    workspace_id: UUID,
    plan: PilotCataloguePlan,
    *,
    after: tuple[UUID, UUID] | None,
    ctx: AuditContext | None,
    reason: str | None,
    deadline: float,
) -> dict:
    """Re-evaluate one page of stale channel evidence and stamp the channels it still describes.

    A channel row recorded under a superseded fingerprint (an older global catalogue digest
    or an earlier per-metric digest) gets its metric's current fingerprint when the recorded
    unit decision still matches the channel and the current catalogue, and every point's
    reported value still converts to its stored value. Any other channel row keeps its
    fingerprint and stays stale. A page holds channel rows of one run, keyed by
    ``(run_id, channel id)``, so it needs one revision and one audit; the report counts
    their points. Without ``ctx`` the page is read-only. With it, the caller commits the
    restamp, the run revision and its audit together. Values, quality, reviews and mappings
    are not changed.
    """
    if ctx is not None and (not ctx.actor_name.strip() or not (reason or "").strip()):
        raise ValueError("Operator identity and restamp reason are required")
    page = (
        select(
            MeasurementChannel.id,
            MeasurementChannel.run_id,
            MeasurementChannel.data_source_id,
            MeasurementChannel.acquisition_id,
            MeasurementChannel.point_count,
        )
        .where(
            MeasurementChannel.workspace_id == workspace_id,
            stale_evidence_condition(unit_evidence_fingerprints(db)),
        )
        .order_by(MeasurementChannel.run_id, MeasurementChannel.id)
        .limit(RESTAMP_CHANNELS)
    )
    if after is not None:
        page = page.where(
            tuple_(MeasurementChannel.run_id, MeasurementChannel.id)
            > tuple_(literal(after[0]), literal(after[1]))
        )
    found = db.execute(page).all()
    if not found:
        return {
            "applied": ctx is not None, "examined": 0, "restamped": 0, "reasons": {},
            "last_key": None,
        }
    candidates, points = [], 0
    for row in found:
        over = candidates and points + row.point_count > RESTAMP_POINTS
        if row.run_id != found[0].run_id or over:
            break
        candidates.append(row)
        points += row.point_count
    run_id = candidates[0].run_id
    if ctx is not None:
        if db.scalar(
            select(Workspace.id).where(Workspace.id == workspace_id).with_for_update(read=True)
        ) is None:
            raise ValueError("Workspace not found")
        source_ids = sorted({row.data_source_id for row in candidates})
        db.scalars(
            select(DataSource.id).where(DataSource.id.in_(source_ids))
            .order_by(DataSource.id).with_for_update()
        ).all()
        if db.scalar(
            select(IngestionJob.id).where(
                IngestionJob.data_source_id.in_(source_ids),
                INGESTION_ACTIVE.sql(IngestionJob.status),
            ).limit(1)
        ) is not None:
            raise ValueError("Drain active source ingestion before restamping evidence")
        db.scalars(select(Run.id).where(Run.id == run_id).with_for_update()).all()
    epoch = read_catalog_epoch(db)
    inventory = ReadinessInventory(db, workspace_id, plan, deadline=deadline)
    current = set(inventory.unit_fingerprints.values())
    wanted = {row.id for row in candidates}
    channels = inventory.channel_lineage(
        [
            stored
            for stored in inventory.stored_channels(
                run_id, sorted({row.acquisition_id for row in candidates})
            )
            if stored.channel.id in wanted
        ]
    )
    reasons: Counter = Counter()
    restamped = 0
    for lineage in channels:
        inventory.check_budget()
        stored = lineage.stored
        channel = stored.channel
        evidence = channel.unit_evidence or {}
        if evidence.get("catalogue_fingerprint") in current:
            continue
        failure = superseded_evidence_reason(inventory, lineage)
        if failure is not None:
            reasons[failure] += stored.row_index.size
            continue
        restamped += stored.row_index.size
        if ctx is not None:
            db.execute(
                update(MeasurementChannel)
                .where(MeasurementChannel.id == channel.id)
                .values(
                    unit_evidence={
                        **evidence,
                        "catalogue_fingerprint": inventory.unit_fingerprints[
                            str(channel.measurement_type_id)
                        ],
                    }
                )
            )
    report = {
        "applied": ctx is not None,
        "examined": sum(lineage.stored.row_index.size for lineage in channels),
        "restamped": restamped,
        "reasons": dict(sorted(reasons.items())),
        "last_key": [str(run_id), str(candidates[-1].id)],
    }
    if ctx is None or not restamped:
        return report
    before = db.scalar(select(Run.data_revision).where(Run.id == run_id))
    (revision,) = bump_run_data_revisions(db, workspace_id=workspace_id, run_ids=[run_id])
    fence_catalog_epoch(db, epoch)
    if not log_event(
        db,
        ctx=ctx,
        action=AuditAction.UPDATE,
        target_type=TargetType.RUN,
        target_id=str(run_id),
        workspace_id=workspace_id,
        before={"data_revision": str(before)},
        after={
            "operation": "scientific_unit_evidence_restamp",
            "reason": (reason or "").strip(),
            "restamped_observations": restamped,
            "data_revision": str(revision.data_revision),
        },
    ):
        raise RuntimeError("Scientific unit evidence restamp audit was not staged")
    inventory.check_budget()
    return report
