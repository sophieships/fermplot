"""Freeze the grouped results Compare displayed, with the readings and design behind them."""

from collections import defaultdict
from collections.abc import Collection, Iterable
from itertools import batched
from typing import Any
from uuid import UUID

from sqlalchemy import false, select, union
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import (
    Acquisition,
    ArtifactEdgeKind,
    ArtifactManifestKind,
    AssayResult,
    Experiment,
    MeasurementChannel,
    MeasurementType,
)
from app.schemas.auth import Principal
from app.schemas.runs import RunComparisonWarning
from app.schemas.scientific_queries import QueryRevision
from app.schemas.series import AcquisitionRead
from app.schemas.treatment_comparison_artifacts import (
    ColumnTimeInputs,
    ComparedAcquisition,
    ComparedExperiment,
    ComparedRun,
    PanelSummaryInputs,
    RunSummaryInput,
    RunTimeInput,
    TimeInputIdentity,
    TreatmentComparisonPayload,
)
from app.schemas.treatment_comparison_specs import TreatmentComparisonSpec
from app.services.artifact_errors import CompareCaptureChanged
from app.services.artifact_preparation import ArtifactEvidence
from app.services.artifact_response_evidence import ArtifactManifestFields
from app.services.artifact_series_pins import (
    AcquisitionPins,
    CataloguePins,
    pin_acquisitions,
    pin_catalogue,
)
from app.services.assay_reads import assay_projection
from app.services.channel_fetch import stored_channel_statement
from app.services.comparison_at_time import TimeCell, TimeSeriesIdentity
from app.services.comparison_treatments import ComparisonTreatments
from app.services.run_comparison import RunComparison, build_run_comparison
from app.services.scientific_catalog import adopted_units

# The ``edge_count`` bound of ``artifact_input_manifests``.
MAX_INPUT_EDGES = 4096
_WARNING_LENGTH = 500


def _reviewed_comparison(
    db: Session, actor: Principal, spec: TreatmentComparisonSpec
) -> RunComparison:
    """Compute the comparison again and check that it is the one the reader reviewed.

    The fingerprint covers the request, the run revisions, the catalog, the event alignment
    and the revision of the design that grouped the runs.

    Raises:
        CompareCaptureChanged: The reviewed identity is not the current one.
    """
    comparison = build_run_comparison(
        db, actor, spec.request.live_request(), missing_code="not_found"
    )
    response, capture = comparison.response, spec.capture
    if (
        capture.fingerprint not in {response.fingerprint, comparison.fingerprint_with_members()}
        or capture.catalog_fingerprint != response.catalog_fingerprint
        or capture.input_revisions
        != [
            QueryRevision.model_validate(item.model_dump(mode="json"))
            for item in response.input_revisions
        ]
    ):
        raise CompareCaptureChanged()
    return comparison


def _summary_inputs(
    treatments: ComparisonTreatments, run_ids: Iterable[UUID]
) -> list[PanelSummaryInputs]:
    order = tuple(run_ids)
    return [
        PanelSummaryInputs(
            panel_id=panel_id,
            members=[
                RunSummaryInput(run_id=run_id, **members[run_id]._asdict())
                for run_id in order
                if run_id in members
            ],
        )
        for panel_id, members in treatments.contributions.items()
    ]


def _time_inputs(cells: list[TimeCell], run_count: int) -> list[ColumnTimeInputs]:
    columns = []
    for resolved in batched(cells, run_count, strict=True):
        column = resolved[0].result
        identities: dict[TimeSeriesIdentity, int] = {}
        inputs = [
            RunTimeInput(
                **cell.model_dump(exclude={"metric_code", "requested_hours"}),
                identity=None
                if identity is None
                else identities.setdefault(identity, len(identities)),
            )
            for cell, identity in resolved
        ]
        columns.append(
            ColumnTimeInputs(
                metric_code=column.metric_code,
                requested_hours=column.requested_hours,
                identities=[
                    TimeInputIdentity(
                        source_kind=source_kind,
                        metric_version=version,
                        unit_id=unit_id,
                        method=method,
                        basis=basis,
                    )
                    for source_kind, version, unit_id, method, basis in identities
                ],
                cells=inputs,
            )
        )
    return columns


def _read_metrics(
    db: Session, workspace_id: UUID, spec: TreatmentComparisonSpec
) -> tuple[CataloguePins, dict[UUID, set[UUID]], dict[str, str | None]]:
    """Pin every metric the comparison read, with the units of all its stored readings.

    A catalogue or plan change can admit a series that was excluded, so excluded series count
    too. The plan decides only for channels that reported no unit, so the last result holds
    its decision for the metrics of those channels alone.
    """
    request = spec.request
    run_ids = [UUID(run_id) for run_id in request.run_ids]
    codes = (
        None
        if request.metrics is None
        else sorted({*request.metrics, *(column.metric_code for column in request.at_times)})
    )
    channel, assay = MeasurementChannel, AssayResult
    channels = (
        stored_channel_statement(workspace_id, run_ids=run_ids, metric_codes=codes)
        .with_only_columns(
            channel.run_id,
            channel.measurement_type_id,
            channel.unit_resolution.in_(("absent", "absent_default")),
            channel.unit_id,
            channel.source_unit_id,
        )
        .order_by(None)
    )
    assays = (
        select(
            assay.run_id,
            assay.measurement_type_id,
            false(),
            assay.unit_id,
            assay.canonical_unit_id,
        )
        .join(MeasurementType, MeasurementType.id == assay.measurement_type_id)
        .outerjoin(Acquisition, Acquisition.id == assay.acquisition_id)
        .where(assay.run_id.in_(run_ids), ~assay_projection())
    )
    if codes is not None:
        assays = assays.where(MeasurementType.code.in_(codes))
    units: dict[UUID, set[UUID]] = defaultdict(set)
    metrics: dict[UUID, set[UUID]] = defaultdict(set)
    without_unit: set[UUID] = set()
    for run_id, metric_id, absent, *unit_ids in db.execute(union(channels, assays)):
        metrics[run_id].add(metric_id)
        units[metric_id].update(unit_id for unit_id in unit_ids if unit_id is not None)
        if absent:
            without_unit.add(metric_id)
    adopted = adopted_units(db)
    adoptions = {metric_id: adopted.get(metric_id) for metric_id in sorted(map(str, without_unit))}
    return pin_catalogue(db, units), metrics, adoptions


def _acquisitions(
    db: Session, workspace_id: UUID, acquisition_ids: Collection[UUID], source_ids: AcquisitionPins
) -> list[ComparedAcquisition]:
    """Describe the contributing acquisitions, each with a source or its manual entries.

    Raises:
        Refusal: An acquisition has neither, so its readings cannot be traced.
    """
    rows = db.scalars(
        select(Acquisition)
        .where(Acquisition.id.in_(acquisition_ids), Acquisition.workspace_id == workspace_id)
        .order_by(Acquisition.id)
    ).all()
    acquisitions = [AcquisitionRead.model_validate(row) for row in rows]
    manual = [item.id for item in acquisitions if item.native_origin.kind == "manual_entry"]
    origin = AssayResult.observation_origin
    entries: dict[UUID, list[UUID]] = defaultdict(list)
    if manual:
        for acquisition_id, entry_id in db.execute(
            select(AssayResult.acquisition_id, origin["entry_id"].astext)
            .where(AssayResult.acquisition_id.in_(manual), origin["kind"].astext == "manual_entry")
            .order_by(AssayResult.acquisition_id, origin["entry_id"].astext)
        ):
            entries[acquisition_id].append(UUID(entry_id))
    if any(not source_ids.source_ids[item.id] and not entries[item.id] for item in acquisitions):
        raise Refusal(RefusalKind.INVALID, "artifact_source_unverified", headers=NO_STORE)
    return [
        ComparedAcquisition(
            **dict(item),
            data_source_ids=source_ids.source_ids[item.id],
            manual_entry_ids=entries[item.id],
        )
        for item in acquisitions
    ]


def _grouped_warnings(warnings: list[RunComparisonWarning]) -> list[dict[str, object]]:
    """Name each warning code once, because a materialization holds few, short warnings.

    The payload lists every warning in full.
    """
    messages: dict[str, list[str]] = defaultdict(list)
    for warning in warnings:
        messages[warning.code].append(warning.message)
    return [
        {
            "code": code,
            "message": said[0]
            if len(said) == 1 and len(said[0]) <= _WARNING_LENGTH
            else f"Warnings with this code in the saved comparison: {len(said)}.",
        }
        for code, said in messages.items()
    ]


def prepare_treatment_comparison(
    db: Session, actor: Principal, spec: TreatmentComparisonSpec
) -> ArtifactEvidence:
    """Prepare the reviewed treatment comparison and every input it pins.

    Raises:
        CompareCaptureChanged: The comparison is no longer the one that was reviewed.
        Refusal: Compare refuses the request, a drawn panel has no result, a reading has no
            verifiable source, or the comparison has more inputs than a manifest can pin.
    """
    workspace_id = active_workspace(actor).id
    comparison = _reviewed_comparison(db, actor, spec)
    response, treatments, lines = comparison.response, comparison.treatments, comparison.lines
    assert treatments is not None
    assert lines is not None
    computed = {grid.panel_id for grid in lines["treatment_grids"]}
    if missing := [item for item in spec.display.panel_ids if item not in computed]:
        raise Refusal(
            RefusalKind.INVALID,
            "artifact_comparison_panel_unavailable",
            headers=NO_STORE,
            panel_ids=missing,
        )

    run_ids = [UUID(run_id) for run_id in spec.request.run_ids]
    summary_inputs = _summary_inputs(treatments, run_ids)
    time_inputs = _time_inputs(comparison.time_cells, len(run_ids))
    owners = {
        member.acquisition_id: member.run_id for panel in summary_inputs for member in panel.members
    } | {
        cell.acquisition_id: cell.run_id
        for column in time_inputs
        for cell in column.cells
        if cell.acquisition_id is not None
    }
    pins = pin_acquisitions(db, workspace_id, owners.items())
    catalogue, metrics, adoptions = _read_metrics(db, workspace_id, spec)
    experiment_id, context_revision = treatments.design
    edges: list[dict[str, Any]] = [
        {
            "edge_kind": ArtifactEdgeKind.EXPERIMENT.value,
            "experiment_id": UUID(experiment_id),
            "context_revision": context_revision,
        },
        *(
            {
                "edge_kind": ArtifactEdgeKind.RUN.value,
                "run_id": revision.run_id,
                "data_revision": revision.data_revision,
                "catalogue_scopes": catalogue.scopes(metrics[revision.run_id]),
            }
            for revision in response.input_revisions
        ),
        *pins.edges,
    ]
    if len(edges) > MAX_INPUT_EDGES:
        raise Refusal(
            RefusalKind.TOO_LARGE,
            "artifact_too_many_inputs",
            headers=NO_STORE,
            used=len(edges),
            limit=MAX_INPUT_EDGES,
        )

    prepared = comparison.prepared
    views = {run.run_id: run.view for run in prepared.runs}
    payload = TreatmentComparisonPayload(
        kind="treatment_comparison:v1",
        request=spec.request,
        display=spec.display,
        calculation_version=response.calculation_version,
        fingerprint=response.fingerprint,
        catalog_fingerprint=response.catalog_fingerprint,
        catalog_rows_fingerprint=prepared.catalog_rows_fingerprint,
        catalogue_epoch=str(prepared.catalogue_epoch),
        experiment=ComparedExperiment(
            id=UUID(experiment_id),
            name=db.execute(
                select(Experiment.name).where(
                    Experiment.id == UUID(experiment_id), Experiment.workspace_id == workspace_id
                )
            ).scalar_one(),
            context_revision=str(context_revision),
        ),
        input_revisions=spec.capture.input_revisions,
        runs=[
            ComparedRun(
                id=UUID(run.id),
                name=run.name,
                data_revision=str(run.data_revision),
                origin_ts_utc=run.origin_ts_utc,
                origin_kind=run.origin_kind,
                view=views[run.id],
            )
            for run in response.runs
        ],
        metrics=response.metrics,
        alignment=response.alignment,
        event_alignment=response.event_alignment,
        anchor_origin=response.anchor_origin,
        occurrence_origin=response.occurrence_origin,
        **lines,
        at_time_results=comparison.times,
        summary_inputs=summary_inputs,
        time_inputs=time_inputs,
        acquisitions=_acquisitions(db, workspace_id, owners.keys(), pins),
        sources=pins.sources,
        missing_series=response.missing_series,
        quality_filter=response.quality_filter,
        quality_exclusions=response.quality_exclusions,
        eligibility_exclusions=response.eligibility_exclusions,
        warnings=response.warnings,
        retained_point_count=sum(len(line.mean) for line in lines["treatment_series"]),
    )
    manifest: ArtifactManifestFields = {
        "manifest_kind": ArtifactManifestKind.TREATMENT_COMPARISON.value,
        "selection": {
            "schema_version": 1,
            "request": spec.request.model_dump(mode="json"),
            "quality_filter": response.quality_filter,
            "calculation_version": response.calculation_version,
            "fingerprint": response.fingerprint,
            "treatment_run_ids": {
                item.id: [str(run_id) for run_id in item.run_ids] for item in treatments.treatments
            },
            "catalogue_units": catalogue.units,
            "unit_adoptions": adoptions,
        },
        "catalog_fingerprint": prepared.catalog_rows_fingerprint,
        "catalogue_epoch": prepared.catalogue_epoch,
        # The lines are statistics on a shared grid, so no count of observations describes them.
        "discovered_series_count": None,
        "original_point_count": None,
        "retained_point_count": None,
        "reduction_algorithm": None,
        "reduction_version": None,
    }
    return (
        payload.model_dump(mode="json"),
        edges,
        manifest,
        {
            "warnings": _grouped_warnings(response.warnings),
            "reviewed_catalog": response.catalog_fingerprint,
        },
    )
