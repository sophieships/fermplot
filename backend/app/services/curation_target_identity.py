"""Source cells that curation targets and the identities the ledger stores for them."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TypeAlias
from uuid import UUID

from app.services.audit_snapshots import JsonValue
from app.services.curation_errors import CurationValidationError

TargetIdentity: TypeAlias = dict[str, JsonValue]


@dataclass(frozen=True, order=True)
class SourceCell:
    """One point's address: a row of a column of a data source's retained file."""

    data_source_id: UUID
    column_name: str
    row_index: int


def cell_target_identities(cells: Sequence[SourceCell]) -> list[TargetIdentity]:
    """Return the stored identity of each cell, in order."""
    return [
        {
            "kind": "measurement",
            "primary": {
                "data_source_id": str(cell.data_source_id),
                "row_index": cell.row_index,
                "column_name": cell.column_name,
            },
        }
        for cell in cells
    ]


def identity_cell(identity: Mapping[str, JsonValue]) -> SourceCell:
    """Return the source cell a stored measurement identity names.

    Raises:
        CurationValidationError: If the identity holds no source cell, or a field of it
            does not hold the value its shape requires, naming the field and the value.
    """
    primary = identity.get("primary")
    if identity.get("kind") != "measurement" or not isinstance(primary, Mapping):
        raise CurationValidationError("Curation target identity names no source cell")
    data_source_id = primary.get("data_source_id")
    row_index = primary.get("row_index")
    column_name = primary.get("column_name")
    try:
        source = UUID(data_source_id) if isinstance(data_source_id, str) else None
    except ValueError:
        source = None
    if source is None:
        raise CurationValidationError(
            f"Curation target identity primary.data_source_id is {data_source_id!r}, "
            "which is not a UUID"
        )
    if isinstance(row_index, bool) or not isinstance(row_index, int) or row_index < 0:
        raise CurationValidationError(
            f"Curation target identity primary.row_index is {row_index!r}, "
            "which is not a row index"
        )
    if not isinstance(column_name, str):
        raise CurationValidationError(
            f"Curation target identity primary.column_name is {column_name!r}, "
            "which is not a column name"
        )
    return SourceCell(source, column_name, row_index)


def column_target_identity(
    *,
    data_source_id: object,
    column_name: str,
) -> list[TargetIdentity]:
    """Return the stable source-column identity for a metric remap."""
    return [
        {
            "kind": "column",
            "data_source_id": str(data_source_id),
            "column_name": column_name,
        }
    ]
