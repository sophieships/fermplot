"""Pack retained points for the live run readers."""

from uuid import UUID

from app.core.quality import validate_quality_value
from app.schemas.run_series import RunComparisonAssaySeries
from app.services.comparison_assays import PreparedAssaySeries
from app.services.run_companions import RunAssayPlotRecord
from app.services.series_queries import PreparedSeries


def _pack_origins(origins: tuple[dict[str, str | int], ...]) -> object:
    if not origins or origins[0]["kind"] != "source_cell":
        return origins
    first = origins[0]
    source = first["data_source_id"]
    column = first["column_name"]
    previous = 0
    steps = []
    for origin in origins:
        row = origin.get("row_index")
        if (
            "cell" in origin
            or origin["kind"] != "source_cell"
            or origin["data_source_id"] != source
            or origin["column_name"] != column
            or not isinstance(row, int)
            or row < 0
        ):
            return origins
        steps.append(row - previous)
        previous = row
    return {
        "kind": "source_cell",
        "data_source_id": source,
        "column_name": column,
        "row_steps": steps,
    }


def _point_columns(item: PreparedSeries) -> dict[str, object]:
    return dict(
        descriptor=item.descriptor,
        variable_name=item.variable_name,
        variable_display_name=item.variable_display_name,
        unit=item.unit,
        observation_origins=_pack_origins(item.observation_origins),
        times=item.times,
        values=item.values,
        reading_notes=item.reading_notes,
        median_interval_hours=item.median_interval_hours,
        original_point_count=item.original_point_count,
        downsampled=item.excluded_point_count > 0,
    )


def pack_run_data_variable(item: PreparedSeries) -> dict[str, object]:
    """Pack one run variable's retained point columns."""
    return dict(
        _point_columns(item),
        display_only_reason=item.display_only_reason,
        qualities=item.qualities[0] if len(set(item.qualities)) == 1 else item.qualities,
        breaks=[
            (index, reason) for index, reason in enumerate(item.gap_reasons) if reason is not None
        ],
        terminal_gap_reason=item.terminal_gap_reason,
    )


def pack_comparison_series(
    item: PreparedSeries, source_names: dict[UUID, str]
) -> dict[str, object]:
    """Pack one comparison series while keeping its alignment columns."""
    origin = item.descriptor.acquisition.native_origin
    return dict(
        _point_columns(item),
        run_id=item.run_id,
        source_display_name=(
            source_names.get(origin.data_source_id) if origin.kind == "source_relative" else None
        ),
        source_time_hours=item.source_time_hours,
        timestamps=item.timestamps,
        qualities=item.qualities,
        summary=item.summary,
        gap_after=item.gap_after,
        frame=item.frame,
        anchor_event_type=item.anchor_event_type,
    )


def pack_comparison_assay_series(item: PreparedAssaySeries) -> RunComparisonAssaySeries:
    """Pack retained assay points with their sample identities and alignment columns."""
    descriptor = item.descriptor
    points = item.points
    return RunComparisonAssaySeries.model_validate(
        dict(
            descriptor=descriptor,
            run_id=item.run_id,
            variable_name=item.variable_name,
            variable_display_name=item.variable_display_name,
            unit=descriptor.unit_symbol,
            sample_ids=[point.sample_id for point in points],
            sample_codes=[point.sample_code for point in points],
            sample_names=[point.sample_name for point in points],
            observation_origins=[point.origin for point in points],
            times=[point.time for point in points],
            source_time_hours=[point.source_hours for point in points],
            timestamps=[point.timestamp for point in points],
            values=[point.value for point in points],
            qualities=[point.quality for point in points],
            summary=item.summary,
            median_interval_hours=item.median_interval_hours,
            original_point_count=item.original_point_count,
            downsampled=item.original_point_count > len(points),
            frame=descriptor.view.frame,
            anchor_event_type=descriptor.view.anchor_event_type,
        )
    )


def pack_run_assay_groups(rows: list[RunAssayPlotRecord]) -> list[dict[str, object]]:
    """Pack plotted assay records while retaining their positions in the lane."""
    groups: dict[tuple[str, str, str | None, str | None], list[tuple[int, RunAssayPlotRecord]]] = {}
    for position, row in enumerate(rows):
        key = (
            row.descriptor.model_dump_json(),
            row.canonical_status,
            row.unit_symbol,
            row.display_only_reason,
        )
        groups.setdefault(key, []).append((position, row))

    packed: list[dict[str, object]] = []
    for entries in groups.values():
        common = entries[0][1]
        assays = [row.assay for _, row in entries]
        packed.append(
            dict(
                descriptor=common.descriptor,
                acquisition_id=common.descriptor.acquisition.id,
                metric_code=common.metric_code,
                metric_display_name=common.metric_display_name,
                canonical_status=common.canonical_status,
                display_only_reason=common.display_only_reason,
                unit_symbol=common.unit_symbol,
                positions=[position for position, _ in entries],
                ids=[assay.id for assay in assays],
                sample_ids=[assay.sample_id for assay in assays],
                observation_origins=[assay.observation_origin for assay in assays],
                reported_values=[assay.value_numeric for assay in assays],
                canonical_values=[
                    None
                    if common.display_only_reason is not None
                    else assay.canonical_value_numeric
                    for assay in assays
                ],
                qualities=[validate_quality_value(assay.quality) for assay in assays],
                censoring=[assay.censoring for assay in assays],
            )
        )
    return packed
