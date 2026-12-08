"""Read models for metric mapping review responses."""

import math
from collections.abc import Callable, Sequence
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import TypeAdapter
from sqlalchemy import SQLColumnExpression, and_, case, func, null, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import Case, TableValuedColumn
from sqlalchemy.sql.functions import Function

from app.core.profiled_table import profiled_channel_header
from app.core.quantity_kinds import GAS_FLOW_KINDS
from app.models.domain import (
    CHANNEL_VALUE_CONDITION_CODES,
    DataSource,
    MeasurementChannel,
    MeasurementType,
    MetricMapping,
    Unit,
    UnitResolutionState,
    UploadedFile,
    ValueCondition,
)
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
from app.schemas.source_profile_matches import SourceProfileReference
from app.services.channel_rules import revision_rules, rule_binds_as
from app.services.column_resolution import PROFILE_METHOD
from app.services.gas_flow_check import check_mapping_binding
from app.services.metric_mapping_commands import candidate_codes
from app.services.source_profile_references import profile_reference, profiled_revisions
from app.services.unit_resolution import UnitResolver, load_unit_resolver

_RESOLUTION_METHOD = TypeAdapter[MappingResolutionMethod](MappingResolutionMethod)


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
        uploaded_filename=uploaded_file.filename if uploaded_file is not None else None,
        checksum=data_source.checksum,
        ingested_at=data_source.ingested_at,
    )


def _candidate_summaries(
    mapping: MetricMapping,
    metrics_by_code: dict[str, MeasurementType],
) -> list[MetricMappingCandidate]:
    return [
        MetricMappingCandidate(
            code=code,
            measurement_type_id=metric.id
            if (metric := metrics_by_code.get(code)) is not None
            else None,
            display_name=metric.name if metric is not None else None,
            is_reviewed=metric.is_reviewed if metric is not None else None,
        )
        for code in candidate_codes(mapping)
    ]


_SAMPLE_POINTS = 5
_FINITE = CHANNEL_VALUE_CONDITION_CODES.index(ValueCondition.FINITE)


_UNITS_DIFFER = and_(
    MeasurementChannel.unit_id.is_not(None),
    MeasurementChannel.source_unit_id.is_not(None),
    MeasurementChannel.source_unit_id != MeasurementChannel.unit_id,
)


def _reported_bound(
    aggregate: Callable[[TableValuedColumn[float | None]], Function[float | None]],
    summary: SQLColumnExpression[float | None],
) -> Case[float | None]:
    reported = func.unnest(MeasurementChannel.source_value).column_valued("reported")
    return case(
        (
            MeasurementChannel.source_value.is_not(None),
            select(aggregate(reported)).scalar_subquery(),
        ),
        (_UNITS_DIFFER, null()),
        else_=summary,
    )


def _sample_values(
    row: tuple[
        UUID,
        str,
        list[int],
        list[float],
        list[float | None],
        list[float | None] | None,
        list[int] | None,
        bool,
        str | None,
    ],
) -> list[MetricMappingSampleValue]:
    _, _, row_indices, times, values, source_values, value_conditions, units_differ, unit = row
    reported: Sequence[float | None]
    if source_values is not None:
        reported = source_values
    elif units_differ:
        reported = [None] * len(row_indices)
    else:
        conditions = value_conditions or [_FINITE] * len(row_indices)
        reported = [
            value if condition == _FINITE and value is not None and not math.isnan(value) else None
            for value, condition in zip(values, conditions, strict=True)
        ]
    return [
        MetricMappingSampleValue(
            row_index=row_index,
            time_hours=time_hours,
            value_numeric=value,
            unit_raw=unit,
        )
        for row_index, time_hours, value in zip(row_indices, times, reported, strict=True)
    ]


def _load_raw_source_contexts(
    db: Session,
    mapping_keys: set[tuple[UUID, str]],
) -> dict[tuple[UUID, str], MetricMappingSourceContext]:
    """Summarise each mapped column's stored channel points as the source reported them."""
    if not mapping_keys:
        return {}

    filters = (
        MeasurementChannel.data_source_id.in_({key[0] for key in mapping_keys}),
        MeasurementChannel.column_name.in_({key[1] for key in mapping_keys}),
    )
    per_row = (
        select(
            MeasurementChannel.data_source_id,
            MeasurementChannel.column_name,
            MeasurementChannel.point_count,
            MeasurementChannel.first_time_hours,
            MeasurementChannel.last_time_hours,
            _reported_bound(func.min, MeasurementChannel.min_value).label("low"),
            _reported_bound(func.max, MeasurementChannel.max_value).label("high"),
            Unit.symbol.label("unit_symbol"),
        )
        .outerjoin(Unit, Unit.id == MeasurementChannel.source_unit_id)
        .where(*filters)
        .subquery()
    )
    aggregates = db.execute(
        select(
            per_row.c.data_source_id,
            per_row.c.column_name,
            func.sum(per_row.c.point_count).label("point_count"),
            func.min(per_row.c.first_time_hours).label("time_hours_min"),
            func.max(per_row.c.last_time_hours).label("time_hours_max"),
            func.min(per_row.c.low).label("value_numeric_min"),
            func.max(per_row.c.high).label("value_numeric_max"),
            func.array_agg(per_row.c.unit_symbol.distinct()).label("unit_symbols"),
        ).group_by(per_row.c.data_source_id, per_row.c.column_name)
    ).all()

    window = slice(1, _SAMPLE_POINTS)
    samples = {
        (row.data_source_id, row.column_name): _sample_values(row._t)
        for row in db.execute(
            select(
                MeasurementChannel.data_source_id,
                MeasurementChannel.column_name,
                MeasurementChannel.row_index[window].label("row_index"),
                MeasurementChannel.time_hours[window].label("time_hours"),
                MeasurementChannel.value[window].label("value"),
                MeasurementChannel.source_value[window].label("source_value"),
                MeasurementChannel.value_condition[window].label("value_condition"),
                _UNITS_DIFFER.label("units_differ"),
                Unit.symbol.label("unit_symbol"),
            )
            .outerjoin(Unit, Unit.id == MeasurementChannel.source_unit_id)
            .where(*filters, MeasurementChannel.chunk_no == 0)
        ).all()
    }

    return {
        (row.data_source_id, row.column_name): MetricMappingSourceContext(
            raw_count=row.point_count,
            unit_raw_values=sorted(symbol for symbol in row.unit_symbols if symbol),
            time_hours_min=row.time_hours_min,
            time_hours_max=row.time_hours_max,
            value_numeric_min=row.value_numeric_min,
            value_numeric_max=row.value_numeric_max,
            sample_values=samples.get((row.data_source_id, row.column_name), []),
        )
        for row in aggregates
        if (row.data_source_id, row.column_name) in mapping_keys
    }


def _rule_sources(
    db: Session,
    mappings: list[MetricMapping],
    metrics: dict[UUID, MeasurementType],
    sources: dict[UUID, DataSource],
    units: UnitResolver | None,
) -> dict[UUID, SourceProfileReference]:
    """Name, by mapping id, the pinned revision whose rule binds each profile mapping."""
    profiled = [mapping for mapping in mappings if mapping.resolution_method == PROFILE_METHOD]
    if not profiled:
        return {}
    # Read after the mappings and past the session's loaded sources: a pin older than the
    # mappings would name a revision whose rules a reprocess has already replaced.
    pins = {
        source_id: revision_id
        for source_id, revision_id in db.execute(
            select(DataSource.id, DataSource.channel_rules_revision_id).where(
                DataSource.id.in_({mapping.data_source_id for mapping in profiled})
            )
        ).tuples()
        if revision_id is not None
    }
    revisions = {
        revision.id: (profile_reference(profile, revision), revision_rules(revision))
        for profile, revision in profiled_revisions(db, set(pins.values()))
    }
    named: dict[UUID, SourceProfileReference] = {}
    for mapping in profiled:
        if mapping.data_source_id not in pins:
            continue
        reference, rules = revisions[pins[mapping.data_source_id]]
        metric_id = mapping.measurement_type_id
        metric = None if metric_id is None else metrics.get(metric_id)
        if rule_binds_as(
            rules.get(mapping.column_name),
            mapping,
            metric,
            units,
            source_header=profiled_channel_header(
                db, sources[mapping.data_source_id], mapping.column_name
            )
            if metric is not None
            else None,
        ):
            named[mapping.id] = reference
    return named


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
    dict[UUID, SourceProfileReference],
    UnitResolver | None,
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
    needs_rule_units = any(
        mapping.resolution_method == PROFILE_METHOD and mapping.measurement_type_id is not None
        for mapping in mappings
    )
    resolver = (
        load_unit_resolver(db)
        if needs_rule_units or any(metric.quantity_kind in GAS_FLOW_KINDS for metric in metrics)
        else None
    )
    if resolver is not None:
        units_by_id = {
            unit_id: unit for unit_id in unit_ids if (unit := resolver.by_id(unit_id)) is not None
        }
    else:
        units = db.query(Unit).filter(Unit.id.in_(unit_ids)).all() if unit_ids else []
        units_by_id = {unit.id: unit for unit in units}
    uploaded_files = (
        db.query(UploadedFile).filter(UploadedFile.id.in_(uploaded_file_ids)).all()
        if uploaded_file_ids
        else []
    )
    candidate_metrics = (
        db.query(MeasurementType).filter(MeasurementType.code.in_(codes)).all() if codes else []
    )
    metrics_by_id = {metric.id: metric for metric in metrics}
    return (
        data_sources_by_id,
        metrics_by_id,
        units_by_id,
        {uploaded_file.id: uploaded_file for uploaded_file in uploaded_files},
        {metric.code: metric for metric in candidate_metrics},
        _load_raw_source_contexts(db, mapping_keys),
        _rule_sources(db, mappings, metrics_by_id, data_sources_by_id, resolver),
        resolver,
    )


def _build_mapping_response(
    mapping: MetricMapping,
    *,
    db: Session,
    data_sources_by_id: dict[UUID, DataSource],
    metrics_by_id: dict[UUID, MeasurementType],
    units_by_id: dict[UUID, Unit],
    uploaded_files_by_id: dict[UUID, UploadedFile],
    candidate_metrics_by_code: dict[str, MeasurementType],
    contexts_by_mapping: dict[tuple[UUID, str], MetricMappingSourceContext],
    rule_sources: dict[UUID, SourceProfileReference],
    gas_units: UnitResolver | None,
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
        MetricMappingSourceContext(raw_count=None),
    )
    admissible_unit_ids = None
    if gas_units is not None and metric is not None and metric.quantity_kind in GAS_FLOW_KINDS:
        admissible_unit_ids = check_mapping_binding(
            mapping,
            metric,
            gas_units,
            source_header=profiled_channel_header(db, data_source, mapping.column_name),
        ).admissible_unit_ids
    return MetricMappingRead(
        id=mapping.id,
        data_source_id=mapping.data_source_id,
        run_id=data_source.run_id,
        original_column=mapping.column_name,
        current_metric=_metric_summary(metric) if metric is not None else None,
        unit=_unit_summary(units_by_id.get(mapping.unit_id)),
        unit_resolution=UnitResolutionState(mapping.unit_resolution),
        unit_symbol_raw=mapping.unit_symbol_raw,
        admissible_unit_ids=admissible_unit_ids,
        resolution_method=_RESOLUTION_METHOD.validate_python(mapping.resolution_method),
        confidence=mapping.confidence,
        candidates=_candidate_summaries(mapping, candidate_metrics_by_code),
        is_confirmed=mapping.is_confirmed,
        ignore_reason=mapping.ignore_reason,
        source_profile=rule_sources.get(mapping.id),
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
            db=db,
            data_sources_by_id=related[0],
            metrics_by_id=related[1],
            units_by_id=related[2],
            uploaded_files_by_id=related[3],
            candidate_metrics_by_code=related[4],
            contexts_by_mapping=related[5],
            rule_sources=related[6],
            gas_units=related[7],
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


def build_single_mapping_response(db: Session, mapping: MetricMapping) -> MetricMappingRead:
    """Return the review response for one mapping."""
    related = _load_related(db, [mapping])
    return _build_mapping_response(
        mapping,
        db=db,
        data_sources_by_id=related[0],
        metrics_by_id=related[1],
        units_by_id=related[2],
        uploaded_files_by_id=related[3],
        candidate_metrics_by_code=related[4],
        contexts_by_mapping=related[5],
        rule_sources=related[6],
        gas_units=related[7],
    )
