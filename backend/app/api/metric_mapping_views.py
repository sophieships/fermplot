"""Read models for metric mapping review responses."""

from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.authorization import scope_workspace_query, workspace_not_found
from app.models.domain import (
    DataSource,
    MeasurementRaw,
    MeasurementType,
    MetricMapping,
    Unit,
    UnitResolutionState,
    UploadedFile,
)
from app.schemas.auth import Principal
from app.schemas.metric_mappings import (
    MappingConfirmationState,
    MappingResolutionMethod,
    MetricMappingCandidate,
    MetricMappingDataSourceSummary,
    MetricMappingListResponse,
    MetricMappingMetricSummary,
    MetricMappingRead,
    MetricMappingSampleValue,
    MetricMappingSourceContext,
    MetricMappingUnitSummary,
)


@dataclass(frozen=True)
class RawSourceAggregate:
    """Aggregated raw source context for one data-source column."""

    raw_count: int
    time_hours_min: float | None
    time_hours_max: float | None
    value_numeric_min: float | None
    value_numeric_max: float | None


def _metric_summary(metric: MeasurementType) -> MetricMappingMetricSummary:
    return MetricMappingMetricSummary(
        id=metric.id,
        code=metric.code,
        display_name=metric.name,
        version=metric.current_version,
        is_reviewed=metric.is_reviewed,
    )


def _unit_summary(unit: Unit | None) -> MetricMappingUnitSummary | None:
    if unit is None:
        return None
    return MetricMappingUnitSummary(
        id=unit.id,
        symbol=unit.symbol,
        name=unit.name,
        unit_type=unit.unit_type,
    )


def _data_source_summary(
    data_source: DataSource,
    uploaded_file: UploadedFile | None,
) -> MetricMappingDataSourceSummary:
    return MetricMappingDataSourceSummary(
        id=data_source.id,
        run_id=data_source.run_id,
        source_type=data_source.source_type,
        source_name=data_source.source_name,
        uploaded_file_id=data_source.uploaded_file_id,
        uploaded_filename=uploaded_file.filename if uploaded_file else None,
        checksum=data_source.checksum,
        ingested_at=data_source.ingested_at,
    )


def candidate_codes(mapping: MetricMapping) -> list[str]:
    """Return the candidate metric codes a mapping recorded, in order."""
    raw_candidates = mapping.candidates_json or []
    codes: list[str] = []
    for candidate in raw_candidates:
        if isinstance(candidate, str) and candidate:
            codes.append(candidate)
        elif isinstance(candidate, dict) and candidate.get("code"):
            codes.append(str(candidate["code"]))
    return codes


def _candidate_summaries(
    mapping: MetricMapping,
    metrics_by_code: dict[str, MeasurementType],
) -> list[MetricMappingCandidate]:
    return [
        MetricMappingCandidate(
            code=code,
            measurement_type_id=metric.id if (metric := metrics_by_code.get(code)) else None,
            display_name=metric.name if metric else None,
            is_reviewed=metric.is_reviewed if metric else None,
        )
        for code in candidate_codes(mapping)
    ]


def _source_context(
    aggregate: RawSourceAggregate,
    *,
    unit_values: list[str],
    sample_rows: list[MeasurementRaw],
) -> MetricMappingSourceContext:
    samples = [
        MetricMappingSampleValue(
            row_index=raw.row_index,
            time_hours=raw.time_hours,
            value_raw=raw.value_raw,
            value_numeric=raw.value_numeric,
            unit_raw=raw.unit_raw,
        )
        for raw in sample_rows
    ]
    return MetricMappingSourceContext(
        raw_count=aggregate.raw_count,
        unit_raw_values=unit_values,
        time_hours_min=aggregate.time_hours_min,
        time_hours_max=aggregate.time_hours_max,
        value_numeric_min=aggregate.value_numeric_min,
        value_numeric_max=aggregate.value_numeric_max,
        sample_values=samples,
    )


def _load_raw_source_contexts(
    db: Session,
    mapping_keys: set[tuple[UUID, str]],
) -> dict[tuple[UUID, str], MetricMappingSourceContext]:
    """Load bounded raw source context without materializing all raw rows."""
    if not mapping_keys:
        return {}

    data_source_ids = {data_source_id for data_source_id, _ in mapping_keys}
    column_names = {column_name for _, column_name in mapping_keys}
    filters = (
        MeasurementRaw.data_source_id.in_(data_source_ids),
        MeasurementRaw.column_name.in_(column_names),
    )

    aggregate_rows = (
        db.query(
            MeasurementRaw.data_source_id,
            MeasurementRaw.column_name,
            func.count(MeasurementRaw.id).label("raw_count"),
            func.min(MeasurementRaw.time_hours).label("time_hours_min"),
            func.max(MeasurementRaw.time_hours).label("time_hours_max"),
            func.min(MeasurementRaw.value_numeric).label("value_numeric_min"),
            func.max(MeasurementRaw.value_numeric).label("value_numeric_max"),
        )
        .filter(*filters)
        .group_by(MeasurementRaw.data_source_id, MeasurementRaw.column_name)
        .all()
    )
    aggregates_by_key = {
        (row.data_source_id, row.column_name): RawSourceAggregate(
            raw_count=row.raw_count,
            time_hours_min=row.time_hours_min,
            time_hours_max=row.time_hours_max,
            value_numeric_min=row.value_numeric_min,
            value_numeric_max=row.value_numeric_max,
        )
        for row in aggregate_rows
    }

    unit_rows = (
        db.query(
            MeasurementRaw.data_source_id,
            MeasurementRaw.column_name,
            MeasurementRaw.unit_raw,
        )
        .filter(
            *filters,
            MeasurementRaw.unit_raw.isnot(None),
            MeasurementRaw.unit_raw != "",
        )
        .distinct()
        .all()
    )
    units_by_key: dict[tuple[UUID, str], set[str]] = {}
    for row in unit_rows:
        units_by_key.setdefault((row.data_source_id, row.column_name), set()).add(row.unit_raw)

    sample_rows_by_key: dict[tuple[UUID, str], list[MeasurementRaw]] = {}
    for data_source_id, column_name in sorted(
        mapping_keys,
        key=lambda key: (str(key[0]), key[1]),
    ):
        sample_rows_by_key[(data_source_id, column_name)] = (
            db.query(MeasurementRaw)
            .filter(
                MeasurementRaw.data_source_id == data_source_id,
                MeasurementRaw.column_name == column_name,
            )
            .order_by(MeasurementRaw.row_index)
            .limit(5)
            .all()
        )

    return {
        key: _source_context(
            aggregate,
            unit_values=sorted(units_by_key.get(key, set())),
            sample_rows=sample_rows_by_key.get(key, []),
        )
        for key, aggregate in aggregates_by_key.items()
        if key in mapping_keys
    }


def _load_related(
    db: Session,
    mappings: list[MetricMapping],
) -> tuple[
    dict[UUID, DataSource],
    dict[UUID, MeasurementType],
    dict[UUID, Unit],
    dict[UUID, UploadedFile],
    dict[str, MeasurementType],
    dict[tuple[UUID, str], MetricMappingSourceContext],
]:
    data_source_ids = {mapping.data_source_id for mapping in mappings}
    metric_ids = {
        mapping.measurement_type_id
        for mapping in mappings
        if mapping.measurement_type_id is not None
    }
    unit_ids = {mapping.unit_id for mapping in mappings if mapping.unit_id is not None}
    codes = {code for mapping in mappings for code in candidate_codes(mapping)}
    mapping_keys = {(mapping.data_source_id, mapping.column_name) for mapping in mappings}

    data_sources = (
        db.query(DataSource).filter(DataSource.id.in_(data_source_ids)).all()
        if data_source_ids
        else []
    )
    data_sources_by_id = {data_source.id: data_source for data_source in data_sources}
    uploaded_file_ids = {
        data_source.uploaded_file_id
        for data_source in data_sources
        if data_source.uploaded_file_id is not None
    }

    metrics = (
        db.query(MeasurementType).filter(MeasurementType.id.in_(metric_ids)).all()
        if metric_ids
        else []
    )
    units = db.query(Unit).filter(Unit.id.in_(unit_ids)).all() if unit_ids else []
    uploaded_files = (
        db.query(UploadedFile).filter(UploadedFile.id.in_(uploaded_file_ids)).all()
        if uploaded_file_ids
        else []
    )
    candidate_metrics = (
        db.query(MeasurementType).filter(MeasurementType.code.in_(codes)).all()
        if codes
        else []
    )
    return (
        data_sources_by_id,
        {metric.id: metric for metric in metrics},
        {unit.id: unit for unit in units},
        {uploaded_file.id: uploaded_file for uploaded_file in uploaded_files},
        {metric.code: metric for metric in candidate_metrics},
        _load_raw_source_contexts(db, mapping_keys),
    )


def _build_mapping_response(
    mapping: MetricMapping,
    *,
    data_sources_by_id: dict[UUID, DataSource],
    metrics_by_id: dict[UUID, MeasurementType],
    units_by_id: dict[UUID, Unit],
    uploaded_files_by_id: dict[UUID, UploadedFile],
    candidate_metrics_by_code: dict[str, MeasurementType],
    contexts_by_mapping: dict[tuple[UUID, str], MetricMappingSourceContext],
) -> MetricMappingRead:
    data_source = data_sources_by_id.get(mapping.data_source_id)
    metric = metrics_by_id.get(mapping.measurement_type_id)
    if data_source is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Metric mapping references missing source data",
        )
    uploaded_file = (
        uploaded_files_by_id.get(data_source.uploaded_file_id)
        if data_source.uploaded_file_id is not None
        else None
    )
    context = contexts_by_mapping.get(
        (mapping.data_source_id, mapping.column_name),
        MetricMappingSourceContext(raw_count=0),
    )
    return MetricMappingRead(
        id=mapping.id,
        data_source_id=mapping.data_source_id,
        run_id=data_source.run_id,
        original_column=mapping.column_name,
        current_metric=_metric_summary(metric) if metric is not None else None,
        unit=_unit_summary(units_by_id.get(mapping.unit_id)),
        unit_resolution=UnitResolutionState(mapping.unit_resolution),
        unit_symbol_raw=mapping.unit_symbol_raw,
        resolution_method=mapping.resolution_method,
        confidence=mapping.confidence,
        candidates=_candidate_summaries(mapping, candidate_metrics_by_code),
        is_confirmed=mapping.is_confirmed,
        data_source=_data_source_summary(data_source, uploaded_file),
        source_data_context=context,
        created_at=mapping.created_at,
        updated_at=mapping.updated_at,
    )


def list_mappings_for_data_sources(
    *,
    db: Session,
    data_source_ids: list[UUID],
    confirmation_state: MappingConfirmationState,
    resolution_method: MappingResolutionMethod | None,
    limit: int,
    offset: int,
) -> MetricMappingListResponse:
    """Return one page of the mappings of these data sources, filtered by review state."""
    if not data_source_ids:
        return MetricMappingListResponse(
            mappings=[],
            total=0,
            limit=limit,
            offset=offset,
            has_more=False,
        )

    query = db.query(MetricMapping).filter(MetricMapping.data_source_id.in_(data_source_ids))
    if confirmation_state == "confirmed":
        query = query.filter(MetricMapping.is_confirmed.is_(True))
    elif confirmation_state == "unconfirmed":
        query = query.filter(MetricMapping.is_confirmed.is_(False))
    if resolution_method is not None:
        query = query.filter(MetricMapping.resolution_method == resolution_method)

    total = query.count()
    mappings = (
        query.order_by(MetricMapping.data_source_id, MetricMapping.column_name)
        .offset(offset)
        .limit(limit)
        .all()
    )
    related = _load_related(db, mappings)
    responses = [
        _build_mapping_response(
            mapping,
            data_sources_by_id=related[0],
            metrics_by_id=related[1],
            units_by_id=related[2],
            uploaded_files_by_id=related[3],
            candidate_metrics_by_code=related[4],
            contexts_by_mapping=related[5],
        )
        for mapping in mappings
    ]
    return MetricMappingListResponse(
        mappings=responses,
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(responses) < total,
    )


def get_mapping_or_404(
    db: Session,
    mapping_id: UUID,
    principal: Principal,
) -> MetricMapping:
    """Return the mapping when its source is in the caller's workspace, else the generic 404."""
    mapping = (
        scope_workspace_query(
            db.query(MetricMapping).join(
                DataSource,
                MetricMapping.data_source_id == DataSource.id,
            ),
            DataSource.workspace_id,
            principal,
        )
        .filter(MetricMapping.id == mapping_id)
        .first()
    )
    if mapping is None:
        raise workspace_not_found()
    return mapping


def build_single_mapping_response(db: Session, mapping: MetricMapping) -> MetricMappingRead:
    """Return the review response for one mapping."""
    related = _load_related(db, [mapping])
    return _build_mapping_response(
        mapping,
        data_sources_by_id=related[0],
        metrics_by_id=related[1],
        units_by_id=related[2],
        uploaded_files_by_id=related[3],
        candidate_metrics_by_code=related[4],
        contexts_by_mapping=related[5],
    )
