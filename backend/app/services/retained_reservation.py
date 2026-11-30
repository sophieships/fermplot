"""The bytes one scalar attempt reserves, sized from its snapshot before its first chunk."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, Engine, SQLColumnExpression, String, cast, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.functions import coalesce

from app.models.domain import DataSource, UploadedFile
from app.schemas.auth import Principal
from app.services.retained_input_files import stored_bound
from app.services.retained_storage import (
    MAX_RETAINED_BYTES,
    RetainedStorageError,
    reserve_scientific_storage,
)

# Every identity set, every number at its longest and the longest enum values encode an
# observation's fixed fields to 1,375 bytes and a provenance record's wrapper to 203.
OBSERVATION_BYTES = 1536
PROVENANCE_BYTES = 256
# One byte of PostgreSQL's JSON text becomes at most six canonical ASCII bytes (DEL is
# written as \u007f), so a record never outgrows its estimate.
ENCODED_BYTES_PER_BYTE = 6
MARGIN_BYTES = 64 * 1024


def text_bytes(expression: SQLColumnExpression[object]) -> coalesce[int]:
    """Return the bytes of an expression's PostgreSQL text, zero for NULL."""
    return func.coalesce(func.octet_length(cast(expression, String)), 0)


def retained_bytes(
    db: Session,
    observations: tuple[int, int],
    workspace_id: UUID,
    run_id: UUID,
    source_ids: list[UUID],
    provenance: Sequence[tuple[Any, ColumnElement[bool], str]],
) -> int:
    """Bound the bytes an attempt's chunks will store, from the snapshot it reads them in.

    ``observations`` is the record count and the database bytes of what varies between
    records; each ``(model, condition, category)`` of ``provenance`` selects rows that are
    captured as one provenance record each.
    """
    records, varying = observations
    total = MARGIN_BYTES + records * OBSERVATION_BYTES + ENCODED_BYTES_PER_BYTE * varying
    source = text_bytes(func.to_jsonb(DataSource.__table__.table_valued()))
    upload = text_bytes(func.to_jsonb(UploadedFile.__table__.table_valued()))
    sources = (
        select(func.count(), func.coalesce(func.sum(source + upload), 0))
        .select_from(DataSource)
        .outerjoin(
            UploadedFile,
            (UploadedFile.id == DataSource.uploaded_file_id)
            & (UploadedFile.workspace_id == workspace_id),
        )
        .where(
            DataSource.id.in_(source_ids),
            DataSource.workspace_id == workspace_id,
            DataSource.run_id == run_id,
        )
    )
    counts = [db.execute(sources).one()]
    for model, condition, _category in provenance:
        size = text_bytes(func.to_jsonb(model.__table__.table_valued()))
        counts.append(
            db.execute(
                select(func.count(), func.coalesce(func.sum(size), 0)).where(condition)
            ).one()
        )
    for count, length in counts:
        total += count * PROVENANCE_BYTES + ENCODED_BYTES_PER_BYTE * length
    return stored_bound(total)


@dataclass
class ScalarReservation:
    """One scalar attempt's admission; ``reservation_id`` is set once it has reserved."""

    request_id: UUID
    attempt_id: UUID
    limit_bytes: int
    reservation_id: UUID | None = None

    def __post_init__(self) -> None:
        """Refuse a configured limit outside 1..2 GiB, whatever the attempt would need."""
        if type(self.limit_bytes) is not int or not 0 < self.limit_bytes <= MAX_RETAINED_BYTES:
            raise ValueError("scientific reservation must be in 1..2GiB")

    @property
    def held(self) -> UUID:
        """Return the reservation the attempt writes against.

        Raises:
            RetainedStorageError: The attempt has not reserved yet.
        """
        if self.reservation_id is None:
            raise RetainedStorageError("retained_reservation_missing")
        return self.reservation_id

    def reserve(
        self, bind: Engine, actor: Principal, estimated_bytes: int, *, storage_root: Path
    ) -> UUID:
        """Reserve the estimate, capped at the limit, against both storage allowances."""
        self.reservation_id = reserve_scientific_storage(
            bind,
            actor,
            request_id=self.request_id,
            attempt_id=self.attempt_id,
            max_bytes=min(estimated_bytes, self.limit_bytes),
            storage_root=storage_root,
        )
        return self.reservation_id
