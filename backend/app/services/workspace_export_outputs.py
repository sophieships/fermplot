"""Export builders for reports, artifacts, boards, and Effects captures."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterator
from typing import Protocol
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.domain import (
    Artifact,
    ArtifactDependency,
    ArtifactEdgeKind,
    ArtifactInputManifest,
    ArtifactMaterialization,
    ArtifactVersion,
    Board,
    BoardCitation,
    BoardItem,
    ExperimentChange,
    ReportPublication,
    ReportPublicationCitation,
    ReportPublicationItem,
)
from app.models.effects_captures import (
    ExperimentAnalysisPlanEffectsPin,
    ExperimentCompletionEffectsPin,
    ExperimentConfirmation,
    ExperimentEffectsCapture,
)
from app.portable.fermplot.workspace_bundle_models import (
    ArtifactBundleRecord,
    ArtifactDependencyRecord,
    ArtifactInputManifestRecord,
    ArtifactMaterializationRecord,
    ArtifactVersionRecord,
    BoardBundleRecord,
    BoardCitationRecord,
    BoardItemRecord,
    BundleAttribution,
    CompletionEffectsPinRecord,
    EffectsCaptureRecord,
    ExperimentConfirmationRecord,
    ExperimentEffectsCapturesRecord,
    PlanRevisionEffectsPinRecord,
    ReportBundleRecord,
    ReportPublicationCitationRecord,
    ReportPublicationItemRecord,
)


class _HasAttribution(Protocol):
    principal_id: UUID
    principal_type: str
    actor_name: str
    credential_kind: str


def _attribution(row: _HasAttribution) -> BundleAttribution:
    return BundleAttribution(
        principal_id=row.principal_id,
        principal_type=row.principal_type,
        actor_name=row.actor_name,
        credential_kind=row.credential_kind,
    )


def _dependency_record(dep: ArtifactDependency) -> ArtifactDependencyRecord:
    record = ArtifactDependencyRecord.model_validate(dep, from_attributes=True)
    if dep.catalogue_scopes is None:
        return record
    return record.model_copy(
        update={
            "catalogue_scopes": {
                key: dep.catalogue_scopes[key] for key in sorted(dep.catalogue_scopes)
            }
        }
    )


def _materialization_record(
    mat: ArtifactMaterialization,
    manifest: ArtifactInputManifest,
    deps: list[ArtifactDependency],
) -> ArtifactMaterializationRecord:
    return ArtifactMaterializationRecord(
        id=mat.id,
        version_id=mat.version_id,
        input_manifest_id=mat.input_manifest_id,
        payload=mat.payload,
        payload_bytes=mat.payload_bytes,
        payload_hash=mat.payload_hash,
        presentation_hash=mat.presentation_hash,
        input_vector_hash=mat.input_vector_hash,
        dedup_key=mat.dedup_key,
        warnings=mat.warnings,
        renderer_profile=mat.renderer_profile,
        renderer_build=mat.renderer_build,
        captured_at=mat.captured_at,
        created_at=mat.created_at,
        input_manifest=ArtifactInputManifestRecord(
            id=manifest.id,
            manifest_kind=manifest.manifest_kind,
            schema_version=manifest.schema_version,
            root_sha256=manifest.root_sha256,
            selection=manifest.selection,
            catalog_fingerprint=manifest.catalog_fingerprint,
            catalogue_epoch=manifest.catalogue_epoch,
            edge_count=manifest.edge_count,
            discovered_series_count=manifest.discovered_series_count,
            original_point_count=manifest.original_point_count,
            retained_point_count=manifest.retained_point_count,
            reduction_algorithm=manifest.reduction_algorithm,
            reduction_version=manifest.reduction_version,
            created_at=manifest.created_at,
            dependencies=[_dependency_record(dep) for dep in deps],
        ),
    )


def build_workspace_effects_captures(
    db: Session,
    workspace_id: UUID,
) -> dict[UUID, ExperimentEffectsCapturesRecord]:
    """Build ``experiments/<experiment_id>/effects_captures.json`` records for a workspace."""
    captures_by_exp: dict[UUID, list[ExperimentEffectsCapture]] = defaultdict(list)
    for row in (
        db.query(ExperimentEffectsCapture)
        .filter(ExperimentEffectsCapture.workspace_id == workspace_id)
        .order_by(
            ExperimentEffectsCapture.experiment_id,
            ExperimentEffectsCapture.created_at,
            ExperimentEffectsCapture.id,
        )
        .all()
    ):
        captures_by_exp[row.experiment_id].append(row)

    comp_pins: dict[UUID, list[ExperimentCompletionEffectsPin]] = defaultdict(list)
    for pin in (
        db.query(ExperimentCompletionEffectsPin)
        .filter(ExperimentCompletionEffectsPin.workspace_id == workspace_id)
        .order_by(
            ExperimentCompletionEffectsPin.experiment_id,
            ExperimentCompletionEffectsPin.snapshot_id,
            ExperimentCompletionEffectsPin.response_id,
        )
        .all()
    ):
        comp_pins[pin.experiment_id].append(pin)

    plan_pins: dict[UUID, list[ExperimentAnalysisPlanEffectsPin]] = defaultdict(list)
    for pin in (
        db.query(ExperimentAnalysisPlanEffectsPin)
        .filter(ExperimentAnalysisPlanEffectsPin.workspace_id == workspace_id)
        .order_by(
            ExperimentAnalysisPlanEffectsPin.experiment_id,
            ExperimentAnalysisPlanEffectsPin.plan_revision_id,
            ExperimentAnalysisPlanEffectsPin.response_id,
        )
        .all()
    ):
        plan_pins[pin.experiment_id].append(pin)

    confs_by_exp: dict[UUID, list[tuple[ExperimentConfirmation, ExperimentChange]]] = defaultdict(
        list
    )
    for conf, change in (
        db.query(ExperimentConfirmation, ExperimentChange)
        .join(
            ExperimentChange,
            (ExperimentChange.id == ExperimentConfirmation.change_id)
            & (ExperimentChange.workspace_id == workspace_id),
        )
        .filter(ExperimentConfirmation.workspace_id == workspace_id)
        .order_by(
            ExperimentConfirmation.experiment_id,
            ExperimentChange.record_revision,
            ExperimentConfirmation.unit_id,
        )
        .all()
    ):
        confs_by_exp[conf.experiment_id].append((conf, change))

    replay_manifests: dict[UUID, set[UUID]] = defaultdict(set)
    for capture_id, manifest_id in (
        db.query(ArtifactDependency.capture_id, ArtifactDependency.manifest_id)
        .filter(
            ArtifactDependency.workspace_id == workspace_id,
            ArtifactDependency.edge_kind == ArtifactEdgeKind.EFFECTS_CAPTURE.value,
            ArtifactDependency.capture_id.is_not(None),
        )
        .all()
    ):
        if capture_id is not None:
            replay_manifests[capture_id].add(manifest_id)

    exp_ids = sorted(
        set(captures_by_exp) | set(comp_pins) | set(plan_pins) | set(confs_by_exp),
        key=str,
    )
    return {
        exp_id: ExperimentEffectsCapturesRecord(
            experiment_id=exp_id,
            workspace_id=workspace_id,
            captures=[
                EffectsCaptureRecord(
                    id=c.id,
                    response_id=c.response_id,
                    plan_revision_id=c.plan_revision_id,
                    model_version=c.model_version,
                    cause=c.cause,
                    payload_digest=c.payload_digest,
                    inputs_digest=c.inputs_digest,
                    payload=json.loads(c.payload),
                    replay_manifest_ids=sorted(replay_manifests.get(c.id, ()), key=str),
                    created_at=c.created_at,
                )
                for c in captures_by_exp.get(exp_id, ())
            ],
            completion_pins=[
                CompletionEffectsPinRecord.model_validate(p, from_attributes=True)
                for p in comp_pins.get(exp_id, ())
            ],
            plan_revision_pins=[
                PlanRevisionEffectsPinRecord.model_validate(p, from_attributes=True)
                for p in plan_pins.get(exp_id, ())
            ],
            confirmations=[
                ExperimentConfirmationRecord(
                    unit_id=conf.unit_id,
                    plan_revision_id=conf.plan_revision_id,
                    change_id=conf.change_id,
                    response_id=conf.response_id,
                    spec_version_id=conf.spec_version_id,
                    record_revision=change.record_revision,
                    committed_at=change.created_at,
                    payload=json.loads(conf.payload),
                )
                for conf, change in confs_by_exp.get(exp_id, ())
            ],
        )
        for exp_id in exp_ids
    }


def preflight_output_bytes(db: Session, workspace_id: UUID) -> int:
    """Sum stored materialization and report manifest bytes before loading payloads."""
    artifact_bytes = (
        db.query(func.coalesce(func.sum(ArtifactMaterialization.payload_bytes), 0))
        .filter(ArtifactMaterialization.workspace_id == workspace_id)
        .scalar()
    )
    report_bytes = (
        db.query(func.coalesce(func.sum(ReportPublication.manifest_bytes), 0))
        .filter(ReportPublication.workspace_id == workspace_id)
        .scalar()
    )
    return int(artifact_bytes or 0) + int(report_bytes or 0)


def iter_workspace_artifacts(db: Session, workspace_id: UUID) -> Iterator[ArtifactBundleRecord]:
    """Stream ``artifacts/<artifact_id>/artifact.json`` records one artifact at a time."""
    artifacts = (
        db.query(Artifact)
        .filter(Artifact.workspace_id == workspace_id)
        .order_by(Artifact.created_at, Artifact.id)
        .all()
    )
    for art in artifacts:
        versions = (
            db.query(ArtifactVersion)
            .filter(
                ArtifactVersion.workspace_id == workspace_id,
                ArtifactVersion.artifact_id == art.id,
            )
            .order_by(ArtifactVersion.version_number, ArtifactVersion.id)
            .all()
        )
        mats = (
            db.query(ArtifactMaterialization)
            .filter(
                ArtifactMaterialization.workspace_id == workspace_id,
                ArtifactMaterialization.artifact_id == art.id,
            )
            .order_by(ArtifactMaterialization.created_at, ArtifactMaterialization.id)
            .all()
        )
        manifest_ids = {m.input_manifest_id for m in mats}
        manifests: dict[UUID, ArtifactInputManifest] = {}
        deps_by_manifest: dict[UUID, list[ArtifactDependency]] = defaultdict(list)
        if manifest_ids:
            manifests = {
                row.id: row
                for row in db.query(ArtifactInputManifest)
                .filter(
                    ArtifactInputManifest.workspace_id == workspace_id,
                    ArtifactInputManifest.id.in_(manifest_ids),
                )
                .all()
            }
            for dep in (
                db.query(ArtifactDependency)
                .filter(
                    ArtifactDependency.workspace_id == workspace_id,
                    ArtifactDependency.manifest_id.in_(manifest_ids),
                )
                .order_by(ArtifactDependency.manifest_id, ArtifactDependency.ordinal)
                .all()
            ):
                deps_by_manifest[dep.manifest_id].append(dep)

        yield ArtifactBundleRecord(
            id=art.id,
            workspace_id=art.workspace_id,
            kind=art.kind,
            title=art.title,
            state=art.state,
            record_revision=art.record_revision,
            version_count=art.version_count,
            head_version_id=art.head_version_id,
            head_materialization_id=art.head_materialization_id,
            author=_attribution(art),
            created_at=art.created_at,
            archived_at=art.archived_at,
            versions=[
                ArtifactVersionRecord(
                    id=v.id,
                    version_number=v.version_number,
                    title=v.title,
                    spec_schema_version=v.spec_schema_version,
                    spec=v.spec,
                    definition_hash=v.definition_hash,
                    author=_attribution(v),
                    created_at=v.created_at,
                )
                for v in versions
            ],
            materializations=[
                _materialization_record(
                    m, manifests[m.input_manifest_id], deps_by_manifest.get(m.input_manifest_id, [])
                )
                for m in mats
            ],
        )


def build_workspace_boards(db: Session, workspace_id: UUID) -> list[BoardBundleRecord]:
    """Build ``boards/<board_id>/board.json`` records for a workspace."""
    boards = (
        db.query(Board)
        .filter(Board.workspace_id == workspace_id)
        .order_by(Board.created_at, Board.id)
        .all()
    )
    if not boards:
        return []

    items_by_board: dict[UUID, list[BoardItem]] = defaultdict(list)
    for item in (
        db.query(BoardItem)
        .filter(BoardItem.workspace_id == workspace_id)
        .order_by(BoardItem.board_id, BoardItem.position, BoardItem.id)
        .all()
    ):
        items_by_board[item.board_id].append(item)

    cits_by_item: dict[UUID, list[BoardCitation]] = defaultdict(list)
    for cit in (
        db.query(BoardCitation)
        .filter(BoardCitation.workspace_id == workspace_id)
        .order_by(BoardCitation.item_id, BoardCitation.ordinal, BoardCitation.id)
        .all()
    ):
        cits_by_item[cit.item_id].append(cit)

    return [
        BoardBundleRecord(
            id=board.id,
            workspace_id=board.workspace_id,
            title=board.title,
            state=board.state,
            record_revision=board.record_revision,
            item_count=board.item_count,
            template_key=board.template_key,
            template_version=board.template_version,
            template_hash=board.template_hash,
            template_bindings=board.template_bindings,
            author=_attribution(board),
            created_at=board.created_at,
            archived_at=board.archived_at,
            items=[
                BoardItemRecord(
                    id=item.id,
                    item_key=item.item_key,
                    position=item.position,
                    artifact_id=item.artifact_id,
                    kind=item.kind,
                    binding=item.binding,
                    pinned_version_id=item.pinned_version_id,
                    pinned_materialization_id=item.pinned_materialization_id,
                    caption=item.caption,
                    layout=item.layout,
                    origin=item.origin,
                    template_key=item.template_key,
                    template_version=item.template_version,
                    template_hash=item.template_hash,
                    template_slot=item.template_slot,
                    author=_attribution(item),
                    created_at=item.created_at,
                    citations=[
                        BoardCitationRecord.model_validate(cit, from_attributes=True)
                        for cit in cits_by_item.get(item.id, ())
                    ],
                )
                for item in items_by_board.get(board.id, ())
            ],
        )
        for board in boards
    ]


def iter_workspace_reports(db: Session, workspace_id: UUID) -> Iterator[ReportBundleRecord]:
    """Stream ``reports/<publication_id>/report.json`` records one publication at a time."""
    publication_ids = [
        pub_id
        for (pub_id,) in db.query(ReportPublication.id)
        .filter(ReportPublication.workspace_id == workspace_id)
        .order_by(ReportPublication.published_at, ReportPublication.id)
        .all()
    ]
    for pub_id in publication_ids:
        pub = (
            db.query(ReportPublication)
            .filter(
                ReportPublication.workspace_id == workspace_id,
                ReportPublication.id == pub_id,
            )
            .one()
        )
        items = (
            db.query(ReportPublicationItem)
            .filter(
                ReportPublicationItem.workspace_id == workspace_id,
                ReportPublicationItem.publication_id == pub.id,
            )
            .order_by(ReportPublicationItem.ordinal, ReportPublicationItem.item_key)
            .all()
        )
        cits = (
            db.query(ReportPublicationCitation)
            .filter(
                ReportPublicationCitation.workspace_id == workspace_id,
                ReportPublicationCitation.publication_id == pub.id,
            )
            .order_by(
                ReportPublicationCitation.narrative_item_key,
                ReportPublicationCitation.ordinal,
            )
            .all()
        )
        yield ReportBundleRecord(
            id=pub.id,
            workspace_id=pub.workspace_id,
            board_id=pub.board_id,
            board_revision=pub.board_revision,
            edition_number=pub.edition_number,
            title=pub.title,
            item_count=pub.item_count,
            chart_panel_count=pub.chart_panel_count,
            retained_point_count=pub.retained_point_count,
            catalogue_epoch=pub.catalogue_epoch,
            manifest=pub.manifest,
            manifest_bytes=pub.manifest_bytes,
            manifest_hash=pub.manifest_hash,
            renderer_profile=pub.renderer_profile,
            acknowledged_narrative=pub.acknowledged_narrative,
            acknowledged_sources=pub.acknowledged_sources,
            acknowledged_warnings=pub.acknowledged_warnings,
            acknowledged_pins=pub.acknowledged_pins,
            author=_attribution(pub),
            receipt_id=pub.receipt_id,
            published_at=pub.published_at,
            created_at=pub.created_at,
            items=[
                ReportPublicationItemRecord.model_validate(item, from_attributes=True)
                for item in items
            ],
            citations=[
                ReportPublicationCitationRecord.model_validate(cit, from_attributes=True)
                for cit in cits
            ],
        )
