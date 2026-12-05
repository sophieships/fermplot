"""Preparation of bounded timeseries artifacts and their source dependencies."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.core.digests import ARTIFACT_V1, canonical_digest, decimal_identity
from app.core.experiment_status import ExperimentStatus
from app.models.domain import (
    AcquisitionSourceSegment,
    ArtifactEdgeKind,
    ArtifactManifestKind,
    DataSource,
    Experiment,
    ExperimentDesignUnit,
    Run,
    Unit,
)
from app.schemas.artifacts import (
    RunConditionEvidence,
    SeriesEvidence,
    SeriesPayload,
    SourceEvidence,
    TimeseriesSpec,
)
from app.schemas.auth import Principal
from app.schemas.prepared_study import PreparedCondition
from app.schemas.scientific_queries import CompareCapture, SeriesQueryResult
from app.services.artifact_errors import ArtifactPreparationError
from app.services.prepared_study import read_unit_conditions
from app.services.scientific_queries import build_series_result


def _series_edges(
    db: Session, workspace_id: UUID, result: SeriesQueryResult
) -> tuple[list[dict], list[dict]]:
    """Pin every consumed run, its acquisitions and the sources those acquisitions parse.

    A pinned source always carries its retained checksum: a source-backed series whose
    source was never digested cannot be published as verified evidence, so preparation
    refuses it rather than saving an unverifiable pin. Manually entered observations pin
    no source and carry their own entry identity in the payload instead.

    Raises:
        ArtifactPreparationError: A consumed source has no retained checksum.
    """
    edges = [
        {
            "edge_kind": ArtifactEdgeKind.RUN.value,
            "run_id": UUID(str(revision.run_id)),
            "data_revision": int(revision.data_revision),
            "catalogue_epoch": int(result.catalogue_epoch),
        }
        for revision in result.input_revisions
    ]
    acquisitions = sorted(
        {
            (series.descriptor.acquisition.id, series.descriptor.acquisition.run_id)
            for series in result.series
        },
        key=lambda pair: str(pair[0]),
    )
    edges.extend(
        {
            "edge_kind": ArtifactEdgeKind.ACQUISITION.value,
            "run_id": run_id,
            "acquisition_id": acquisition_id,
        }
        for acquisition_id, run_id in acquisitions
    )
    if not acquisitions:
        return edges, []
    sources = db.execute(
        select(DataSource.id, DataSource.checksum)
        .join(
            AcquisitionSourceSegment,
            AcquisitionSourceSegment.data_source_id == DataSource.id,
        )
        .where(
            AcquisitionSourceSegment.acquisition_id.in_(
                [acquisition_id for acquisition_id, _ in acquisitions]
            ),
            AcquisitionSourceSegment.workspace_id == workspace_id,
        )
        .distinct()
        .order_by(DataSource.id)
    ).all()
    if any(checksum is None for _, checksum in sources):
        raise ArtifactPreparationError("artifact_source_unverified")
    edges.extend(
        {
            "edge_kind": ArtifactEdgeKind.DATA_SOURCE.value,
            "data_source_id": source_id,
            "source_sha256": checksum,
        }
        for source_id, checksum in sources
    )
    return edges, [
        {"data_source_id": source_id, "sha256": checksum} for source_id, checksum in sources
    ]


def _run_condition(
    assignments: list[PreparedCondition], symbols: dict[UUID, str]
) -> RunConditionEvidence:
    by_factor = {}
    for assignment in assignments:
        if assignment.kind == "planned" or assignment.factor_id not in by_factor:
            by_factor[assignment.factor_id] = assignment
    levels = sorted(by_factor.values(), key=lambda level: level.factor_name.encode("utf-16-be"))
    keys = []
    labels = []
    order: list[float | str] = []
    for level in levels:
        if level.value_numeric is not None:
            symbol = symbols.get(level.unit_id) if level.unit_id is not None else None
            unit = "dimensionless" if level.dimensionless else symbol or "Unit label unavailable"
            keys.append(decimal_identity(level.value_numeric))
            labels.append(f"{level.factor_name}: {level.value_numeric} {unit}")
            order.append(float(level.value_numeric))
        else:
            assert level.value_categorical is not None
            keys.append(level.value_categorical)
            labels.append(f"{level.factor_name}: {level.value_categorical}")
            order.append(level.value_categorical)
    identity = [
        [str(level.factor_version_id), str(level.unit_id), level.dimensionless, key]
        for level, key in zip(levels, keys, strict=True)
    ]
    return RunConditionEvidence(
        key=canonical_digest(identity, ARTIFACT_V1), label=" · ".join(labels), order=order
    )


def _read_series_runs(
    db: Session, workspace_id: UUID, result: SeriesQueryResult
) -> tuple[dict[UUID, str], dict[UUID, RunConditionEvidence], list[dict]]:
    """Read captured run labels and conditions with the study contexts they consume."""
    run_ids = {item.run_id for item in result.runs}
    labels = {
        run_id: name
        for run_id, name in db.execute(
            select(Run.id, Run.name).where(Run.id.in_(run_ids), Run.workspace_id == workspace_id)
        )
    }
    unit = ExperimentDesignUnit
    bindings = db.execute(
        select(
            unit.current_run_id,
            unit.id,
            Experiment.id,
            Experiment.context_revision,
            Experiment.status,
        )
        .join(Experiment, Experiment.id == unit.experiment_id)
        .where(
            unit.workspace_id == workspace_id,
            unit.current_run_id.in_(run_ids),
            unit.retired_at.is_(None),
        )
    ).all()
    assignments = read_unit_conditions(db, workspace_id, [row[1] for row in bindings])
    unit_ids = {
        level.unit_id
        for levels in assignments.values()
        for level in levels
        if level.unit_id is not None
    }
    symbols = {
        unit_id: symbol
        for unit_id, symbol in (
            db.execute(select(Unit.id, Unit.symbol).where(Unit.id.in_(unit_ids)))
            if unit_ids
            else ()
        )
    }
    conditions = {}
    contexts = {}
    for run_id, unit_id, experiment_id, revision, status in bindings:
        if run_id is not None and unit_id in assignments:
            conditions[run_id] = _run_condition(assignments[unit_id], symbols)
        if status != ExperimentStatus.ARCHIVED:
            contexts[experiment_id] = revision
    edges = [
        {
            "edge_kind": ArtifactEdgeKind.EXPERIMENT.value,
            "experiment_id": experiment_id,
            "context_revision": contexts[experiment_id],
            "catalogue_epoch": int(result.catalogue_epoch),
        }
        for experiment_id in sorted(contexts)
    ]
    return labels, conditions, edges


def prepare_timeseries(
    db: Session, actor: Principal, spec: TimeseriesSpec, expected_capture: CompareCapture | None
) -> tuple[dict, list[dict], dict, dict]:
    """Prepare sparse series evidence and the inputs it pins."""
    workspace_id = active_workspace(actor).id
    result, event_alignment = build_series_result(
        db,
        actor,
        spec.query,
        expected_capture=expected_capture,
    )
    capture = (
        CompareCapture(
            input_revisions=result.input_revisions,
            catalog_fingerprint=result.catalog_fingerprint,
            event_alignment=event_alignment,
        )
        if event_alignment is not None
        else None
    )
    edges, sources = _series_edges(db, workspace_id, result)
    labels, conditions, context_edges = _read_series_runs(db, workspace_id, result)
    edges.extend(context_edges)
    payload = SeriesPayload(
        kind="timeseries:v1",
        sources=[SourceEvidence(**source) for source in sources],
        series_representation=result.series_representation,
        catalog_fingerprint=result.catalog_fingerprint,
        catalogue_epoch=result.catalogue_epoch,
        input_revisions=result.input_revisions,
        runs=result.runs,
        reduction_algorithm=result.reduction_algorithm,
        reduction_version=result.reduction_version,
        point_budget=result.point_budget,
        discovered_series=result.discovered_series,
        original_point_count=result.original_point_count,
        retained_point_count=result.retained_point_count,
        excluded_point_count=result.excluded_point_count,
        series=[
            SeriesEvidence(
                series_id=item.series_id,
                run_label=labels[item.run_id],
                **item.model_dump(exclude={"series_id"}),
                **({"run_condition": conditions[item.run_id]} if item.run_id in conditions else {}),
            )
            for item in result.series
        ],
        missing_series=result.missing_series,
        quality_filter=result.quality_filter,
        events=result.events,
        phases=result.phases,
        compare_capture=capture,
    )
    manifest = {
        "manifest_kind": ArtifactManifestKind.SERIES_SELECTION.value,
        "selection": {
            "schema_version": 1,
            "query": spec.query.model_dump(mode="json"),
            "quality_filter": result.quality_filter,
            "reduction_algorithm": result.reduction_algorithm,
            "reduction_version": result.reduction_version,
        },
        "catalog_fingerprint": result.catalog_fingerprint,
        "catalogue_epoch": int(result.catalogue_epoch),
        "discovered_series_count": result.discovered_series,
        "original_point_count": result.original_point_count,
        "retained_point_count": result.retained_point_count,
        "reduction_algorithm": result.reduction_algorithm,
        "reduction_version": result.reduction_version,
    }
    if capture is not None:
        manifest["selection"]["compare_capture"] = capture.model_dump(mode="json")
    warnings = [
        {"code": item.code, "message": item.message, "detail": item.detail}
        for item in result.diagnostics
    ]
    return payload.model_dump(mode="json"), edges, manifest, {"warnings": warnings}
