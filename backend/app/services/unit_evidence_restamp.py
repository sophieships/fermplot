"""Restamp of stored channel unit evidence recorded under a superseded fingerprint."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import TypedDict
from uuid import UUID

from sqlalchemy import func, literal, select, tuple_, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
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
from app.services.readiness_records import ChannelLineage
from app.services.run_data_revisions import bump_run_data_revisions
from app.services.scientific_catalog import (
    fence_catalog_epoch,
    read_catalog_epoch,
    stale_evidence_condition,
    unit_evidence_fingerprints,
)
from app.services.scientific_readiness import ReadinessInventory

RESTAMP_ROWS = 100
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
        and (mapping.unit_symbol_raw is None or mapping.unit_symbol_raw == "")
    )


def superseded_evidence_reason(
    inventory: ReadinessInventory, lineage: ChannelLineage
) -> str | None:
    """Return why a channel row's superseded evidence cannot be restamped, or None if it holds.

    The recorded mapping decision must still describe the row and the current catalogue,
    and the reported unit and values must still explain every stored value of the row's
    channel under the approved current units. A channel whose source never reported a unit
    is withheld under every canonical target, so a changed target does not change its
    admission.
    """
    channel = lineage.stored.channel
    approval = inventory.approvals.get(channel.measurement_type_id)
    if approval is None or channel.measurement_type_id is None:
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
    if not inventory.channel_is_historical(lineage, approval):
        return "unit_evidence_changed"
    return None


class _RestampReport(TypedDict):
    applied: bool
    examined: int
    restamped: int
    reasons: dict[str, int]
    last_key: list[str] | None


def restamp_superseded_evidence(
    db: Session,
    workspace_id: UUID,
    plan: PilotCataloguePlan,
    *,
    after: Sequence[UUID] | None,
    ctx: AuditContext | None,
    reason: str | None,
    deadline: float,
) -> _RestampReport:
    """Re-evaluate one page of stale channel evidence and stamp the channels it still describes.

    A channel row recorded under a superseded fingerprint (an older global catalogue digest
    or an earlier per-metric digest) gets its metric's current fingerprint when the recorded
    unit decision still matches the row and the current catalogue, and the reported unit and
    values still explain every stored value of its channel. A channel is restamped whole:
    one stale row that fails keeps every stale row of the channel stale.

    A page holds whole channels of one run, keyed by ``(run_id, ingestion job, acquisition
    source segment)``, so it needs one revision and one audit. It takes channels while they
    fit in ``RESTAMP_ROWS`` channel rows and ``RESTAMP_POINTS`` points, and always takes
    the first. The report counts the points of stale rows. Without ``ctx`` the page is
    read-only. With it, the caller commits the restamp, the run revision and its audit
    together. Values, quality, reviews and mappings are not changed.
    """
    if ctx is not None and (not ctx.actor_name.strip() or not (reason or "").strip()):
        raise ValueError("Operator identity and restamp reason are required")
    channel_key = (
        MeasurementChannel.run_id,
        MeasurementChannel.ingestion_job_id,
        MeasurementChannel.acquisition_source_segment_id,
    )
    page = (
        select(
            *channel_key,
            MeasurementChannel.data_source_id,
            MeasurementChannel.acquisition_id,
            func.array_agg(MeasurementChannel.id, type_=ARRAY(PG_UUID(as_uuid=True))).label(
                "row_ids"
            ),
            func.sum(MeasurementChannel.point_count).label("points"),
        )
        .where(MeasurementChannel.workspace_id == workspace_id)
        .group_by(
            *channel_key, MeasurementChannel.data_source_id, MeasurementChannel.acquisition_id
        )
        .having(func.bool_or(stale_evidence_condition(unit_evidence_fingerprints(db))))
        .order_by(*channel_key)
        .limit(RESTAMP_ROWS)
    )
    if after is not None:
        page = page.where(tuple_(*channel_key) > tuple_(*(literal(part) for part in after)))
    found = db.execute(page).all()
    if not found:
        return {
            "applied": ctx is not None,
            "examined": 0,
            "restamped": 0,
            "reasons": {},
            "last_key": None,
        }
    candidates, rows, points = [], 0, 0
    for channel in found:
        over = (
            rows + len(channel.row_ids) > RESTAMP_ROWS or points + channel.points > RESTAMP_POINTS
        )
        if channel.run_id != found[0].run_id or (candidates and over):
            break
        candidates.append(channel)
        rows += len(channel.row_ids)
        points += channel.points
    run_id = candidates[0].run_id
    if ctx is not None:
        if (
            db.scalar(
                select(Workspace.id).where(Workspace.id == workspace_id).with_for_update(read=True)
            )
            is None
        ):
            raise ValueError("Workspace not found")
        source_ids = sorted({row.data_source_id for row in candidates})
        db.scalars(
            select(DataSource.id)
            .where(DataSource.id.in_(source_ids))
            .order_by(DataSource.id)
            .with_for_update()
        ).all()
        if (
            db.scalar(
                select(IngestionJob.id)
                .where(
                    IngestionJob.data_source_id.in_(source_ids),
                    INGESTION_ACTIVE.sql(IngestionJob.status),
                )
                .limit(1)
            )
            is not None
        ):
            raise ValueError("Drain active source ingestion before restamping evidence")
        db.scalars(select(Run.id).where(Run.id == run_id).with_for_update()).all()
    epoch = read_catalog_epoch(db)
    inventory = ReadinessInventory(db, workspace_id, plan, deadline=deadline)
    current = set(inventory.unit_fingerprints.values())
    channels: dict[tuple[UUID, UUID], list[ChannelLineage]] = {}
    for lineage in inventory.channel_lineage(
        inventory.stored_channels(
            run_id,
            sorted({channel.acquisition_id for channel in candidates}),
            sorted(row_id for channel in candidates for row_id in channel.row_ids),
        )
    ):
        channel = lineage.stored.channel
        fingerprint = (channel.unit_evidence or {}).get("catalogue_fingerprint")
        if fingerprint is not None and fingerprint not in current:
            channels.setdefault(
                (channel.ingestion_job_id, channel.acquisition_source_segment_id), []
            ).append(lineage)
    reasons: Counter[str] = Counter()
    examined = restamped = 0
    for stale in channels.values():
        inventory.check_budget()
        size = sum(lineage.stored.row_index.size for lineage in stale)
        examined += size
        failure = next(
            (
                found_reason
                for lineage in stale
                if (found_reason := superseded_evidence_reason(inventory, lineage)) is not None
            ),
            None,
        )
        if failure is not None:
            reasons[failure] += size
            continue
        restamped += size
        if ctx is None:
            continue
        for lineage in stale:
            channel = lineage.stored.channel
            db.execute(
                update(MeasurementChannel)
                .where(MeasurementChannel.id == channel.id)
                .values(
                    unit_evidence={
                        **(channel.unit_evidence or {}),
                        "catalogue_fingerprint": inventory.unit_fingerprints[
                            str(channel.measurement_type_id)
                        ],
                    }
                )
            )
    report: _RestampReport = {
        "applied": ctx is not None,
        "examined": examined,
        "restamped": restamped,
        "reasons": dict(sorted(reasons.items())),
        "last_key": [
            str(run_id),
            str(candidates[-1].ingestion_job_id),
            str(candidates[-1].acquisition_source_segment_id),
        ],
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
