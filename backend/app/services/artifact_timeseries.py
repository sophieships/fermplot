"""Preparation of bounded time series artifacts and their source dependencies."""

from collections import defaultdict
from collections.abc import Collection
from itertools import batched
from typing import Any, TypedDict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import active_workspace
from app.core.digests import ARTIFACT_V1, canonical_digest, decimal_identity
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import (
    AcquisitionSourceSegment,
    ArtifactEdgeKind,
    ArtifactManifestKind,
    DataSource,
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
from app.schemas.scientific_queries import SERIES_RUN_LIMIT, CompareCapture
from app.services.artifact_input_pins import CatalogueUnits
from app.services.artifact_preparation import ArtifactEvidence
from app.services.artifact_response_evidence import ArtifactManifestFields
from app.services.prepared_study import read_unit_conditions
from app.services.response_input_digests import ResponseCatalogue
from app.services.scientific_queries import build_series_result
from app.services.series_queries import PreparedSeriesRead


class _SourceEvidenceFields(TypedDict):
    data_source_id: UUID
    sha256: str


def _series_edges(
    db: Session, workspace_id: UUID, prepared: PreparedSeriesRead
) -> tuple[list[dict[str, Any]], list[_SourceEvidenceFields], CatalogueUnits]:
    """Pin every consumed run, its acquisitions and the sources those acquisitions parse.

    A pinned source always carries its retained checksum: a source-backed series whose
    source was never digested cannot be published as verified evidence, so preparation
    refuses it rather than saving an unverifiable pin. Manually entered observations pin
    no source and carry their own entry identity in the payload instead.

    Raises:
        Refusal: A consumed source has no retained checksum.
    """
    metric_units: dict[UUID, set[UUID]] = defaultdict(set)
    metrics_by_run: dict[UUID, set[UUID]] = defaultdict(set)
    for series in prepared.series:
        metric_id = series.descriptor.metric_id
        metrics_by_run[UUID(series.run_id)].add(metric_id)
        units = metric_units[metric_id]
        units.update(series.source_unit_ids)
        if series.descriptor.unit_id is not None:
            units.add(series.descriptor.unit_id)
    scopes = {}
    if metric_units:
        catalogue = ResponseCatalogue.load(db)
        for metric_id, units in metric_units.items():
            digest = catalogue.metric_scope(metric_id, units)
            assert digest is not None
            scopes[metric_id] = digest
    catalogue_units = {
        str(metric_id): sorted(map(str, units)) for metric_id, units in metric_units.items()
    }
    edges: list[dict[str, Any]] = [
        {
            "edge_kind": ArtifactEdgeKind.RUN.value,
            "run_id": revision.run_id,
            "data_revision": revision.data_revision,
            "catalogue_scopes": {
                str(metric_id): scopes[metric_id] for metric_id in metrics_by_run[revision.run_id]
            },
        }
        for revision in prepared.input_revisions
    ]
    acquisitions = sorted(
        {
            (series.descriptor.acquisition.id, series.descriptor.acquisition.run_id)
            for series in prepared.series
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
        return edges, [], catalogue_units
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
    source_evidence: list[_SourceEvidenceFields] = []
    for source_id, checksum in sources:
        if checksum is None:
            raise Refusal(RefusalKind.INVALID, "artifact_source_unverified", headers=NO_STORE)
        edges.append(
            {
                "edge_kind": ArtifactEdgeKind.DATA_SOURCE.value,
                "data_source_id": source_id,
                "source_sha256": checksum,
            }
        )
        source_evidence.append({"data_source_id": source_id, "sha256": checksum})
    return edges, source_evidence, catalogue_units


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
            unit = "" if level.dimensionless else f" {symbol or 'Unit label unavailable'}"
            keys.append(decimal_identity(level.value_numeric))
            labels.append(f"{level.factor_name}: {level.value_numeric}{unit}")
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


def read_series_conditions(
    db: Session, workspace_id: UUID, run_ids: Collection[UUID]
) -> dict[UUID, RunConditionEvidence]:
    """Read the conditions used to label and group the plotted runs."""
    if not run_ids:
        return {}
    unit = ExperimentDesignUnit
    bindings = db.execute(
        select(unit.current_run_id, unit.id).where(
            unit.workspace_id == workspace_id,
            unit.current_run_id.in_(run_ids),
            unit.retired_at.is_(None),
        )
    ).all()
    assignments = {
        unit_id: levels
        for batch in batched((unit_id for _, unit_id in bindings), SERIES_RUN_LIMIT, strict=False)
        for unit_id, levels in read_unit_conditions(db, workspace_id, batch).items()
    }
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
    return {
        run_id: _run_condition(assignments[unit_id], symbols)
        for run_id, unit_id in bindings
        if run_id is not None and unit_id in assignments
    }


def prepare_timeseries(
    db: Session, actor: Principal, spec: TimeseriesSpec, expected_capture: CompareCapture | None
) -> ArtifactEvidence:
    """Prepare sparse series evidence and the inputs it pins."""
    workspace_id = active_workspace(actor).id
    result, prepared = build_series_result(
        db,
        actor,
        spec.query,
        expected_capture=expected_capture,
    )
    capture = (
        CompareCapture(
            input_revisions=result.input_revisions,
            catalog_fingerprint=result.catalog_fingerprint,
            event_alignment=prepared.event_alignment,
        )
        if prepared.event_alignment is not None
        else None
    )
    edges, sources, catalogue_units = _series_edges(db, workspace_id, prepared)
    plotted_runs = {item.run_id for item in result.series}
    labels = dict(
        db.execute(
            select(Run.id, Run.name).where(
                Run.id.in_(plotted_runs), Run.workspace_id == workspace_id
            )
        )
        .tuples()
        .all()
    )
    conditions = read_series_conditions(db, workspace_id, plotted_runs)
    payload = SeriesPayload(
        kind="timeseries:v1",
        sources=[SourceEvidence(**source) for source in sources],
        series_representation=result.series_representation,
        catalog_fingerprint=prepared.catalog_rows_fingerprint,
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
    manifest: ArtifactManifestFields = {
        "manifest_kind": ArtifactManifestKind.SERIES_SELECTION.value,
        "selection": {
            "schema_version": 1,
            "query": spec.query.model_dump(mode="json"),
            "quality_filter": result.quality_filter,
            "reduction_algorithm": result.reduction_algorithm,
            "reduction_version": result.reduction_version,
            "catalogue_units": catalogue_units,
            "run_condition_keys": {
                str(run_id): conditions[run_id].key if run_id in conditions else None
                for run_id in sorted(plotted_runs)
            },
        },
        "catalog_fingerprint": prepared.catalog_rows_fingerprint,
        "catalogue_epoch": int(result.catalogue_epoch),
        "discovered_series_count": result.discovered_series,
        "original_point_count": result.original_point_count,
        "retained_point_count": result.retained_point_count,
        "reduction_algorithm": result.reduction_algorithm,
        "reduction_version": result.reduction_version,
    }
    if capture is not None:
        manifest["selection"]["compare_capture"] = capture.model_dump(mode="json")
    warnings: list[dict[str, object]] = [
        {"code": item.code, "message": item.message, "detail": item.detail}
        for item in result.diagnostics
    ]
    return payload.model_dump(mode="json"), edges, manifest, {"warnings": warnings}
