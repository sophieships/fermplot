"""The coded failure of an ingestion whose file yields no row, or no row that normalises."""

from collections.abc import Mapping
from typing import Any

EMPTY_NORMALIZATION_CODE = "no_columns_matched_metric_catalog"
EMPTY_PARSE_CODE = "no_rows_parsed"


def empty_ingestion_code(rows_parsed: int, rows_normalized: int) -> str | None:
    """Return the code an ingestion fails with for yielding no rows, or None when it has some."""
    if rows_parsed <= 0:
        return EMPTY_PARSE_CODE
    return None if rows_normalized > 0 else EMPTY_NORMALIZATION_CODE


def unparsed_failure(
    total_rows: int, rows_parsed: int, original_columns: list[Any]
) -> tuple[str, dict[str, Any]]:
    """Return ``(error_message, error_detail)`` for a file that yielded no rows at all."""
    message = f"No measurement rows were parsed from the file; {total_rows} data rows read"
    return message, {
        "step": "parse",
        "code": EMPTY_PARSE_CODE,
        "message": message,
        "total_rows": total_rows,
        "rows_parsed": rows_parsed,
        "original_columns": original_columns,
    }


def unnormalized_failure(
    rows_parsed: int,
    catalog_size: int,
    unresolved_columns: list[Any],
    labels: Mapping[str, str],
    *,
    source_format: str,
    column_noun: str,
) -> tuple[str, dict[str, Any]]:
    """Return ``(error_message, error_detail)`` for parsed rows of which none normalised.

    Args:
        rows_parsed: How many raw records the file yielded.
        catalog_size: How many metrics the catalogue holds.
        unresolved_columns: The channels whose binding names no metric, sorted.
        labels: Each channel's label in messages, where it differs from its name.
        source_format: The producer's name for the file's format.
        column_noun: The producer's plural name for the file's columns.
    """
    message = (
        f"No {source_format} {column_noun} matched "
        f"the metric catalog; 0 of {rows_parsed} rows normalized"
    )
    if catalog_size == 0:
        message += (
            ". The metric catalog is empty; seed it with "
            "'python -m app.db.seeds.runner metrics'"
        )
    elif unresolved_columns:
        named = (labels.get(name, name) for name in unresolved_columns)
        message += f". Unmatched {column_noun}: {', '.join(named)}"
    return message, {
        "step": "normalize",
        "code": EMPTY_NORMALIZATION_CODE,
        "message": message,
        "rows_parsed": rows_parsed,
        "rows_normalized": 0,
        "metric_catalog_size": catalog_size,
        "unresolved_columns": unresolved_columns,
    }
