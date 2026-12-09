"""Pack retained points for the live run readers."""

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
            origin["kind"] != "source_cell"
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
        qualities=item.qualities[0] if len(set(item.qualities)) == 1 else item.qualities,
        breaks=[
            (index, reason) for index, reason in enumerate(item.gap_reasons) if reason is not None
        ],
        terminal_gap_reason=item.terminal_gap_reason,
    )


def pack_comparison_series(item: PreparedSeries) -> dict[str, object]:
    """Pack one comparison series while keeping its alignment columns."""
    return dict(
        _point_columns(item),
        run_id=item.run_id,
        source_time_hours=item.source_time_hours,
        timestamps=item.timestamps,
        qualities=item.qualities,
        summary=item.summary,
        gap_after=item.gap_after,
        frame=item.frame,
        anchor_event_type=item.anchor_event_type,
    )
