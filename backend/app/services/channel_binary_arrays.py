"""Binary-protocol PostgreSQL array fetch and NumPy decoding for stored channels."""

from __future__ import annotations

import struct
from collections.abc import Buffer, Sequence
from typing import NamedTuple, cast
from uuid import UUID

import numpy as np
import psycopg
from numpy.typing import NDArray
from psycopg import sql
from psycopg.adapt import Loader
from psycopg.pq import Format
from sqlalchemy.orm import Session

from app.models.domain import CHANNEL_VALUE_CONDITION_CODES, ValueCondition

_FINITE = CHANNEL_VALUE_CONDITION_CODES.index(ValueCondition.FINITE)
CHANNEL_ARRAY_DTYPES: dict[str, np.dtype] = {
    "time_hours": np.dtype(">f8"),
    "value": np.dtype(">f8"),
    "row_index": np.dtype(">i4"),
    "ts_utc": np.dtype(">i8"),
    "quality": np.dtype(">i2"),
    "value_condition": np.dtype(">i2"),
    "source_value": np.dtype(">f8"),
}
_CORE_ARRAY_COLUMNS = (
    "time_hours",
    "value",
    "row_index",
    "ts_utc",
    "quality",
    "value_condition",
)
_RAW_ARRAY_OIDS = tuple(
    psycopg.postgres.types[name].array_oid for name in ("float8", "int4", "timestamptz", "int2")
)


class _RawArrayBytesLoader(Loader):
    """Return PostgreSQL's binary array wire payload directly without per-element Python boxing."""

    format = Format.BINARY

    def load(self, data: Buffer) -> Buffer:
        return data


class DecodedChannelArrays(NamedTuple):
    """Decoded NumPy arrays for one ``measurement_channels`` row."""

    time_hours: NDArray[np.float64]
    value: NDArray[np.float64]
    row_index: NDArray[np.int64]
    instants: NDArray[np.int64] | None
    quality: NDArray[np.int16] | None
    unavailable: NDArray[np.bool_] | None
    source_value: NDArray[np.float64] | None


def decode_binary_array(data: Buffer, wire: np.dtype, native: type, null: float) -> NDArray:
    """Return a one-dimensional array from PostgreSQL's binary array form, as ``array_send``."""
    dimensions, has_null, _element_type = struct.unpack_from(">iii", data)
    if not dimensions:
        return np.empty(0, dtype=native)
    count = struct.unpack_from(">i", data, 12)[0]
    if not has_null:
        cell = np.dtype([("length", ">i4"), ("value", wire)])
        # copy=True guarantees the returned array owns its buffer and never retains a
        # psycopg PGresult memoryview past cursor exit.
        return np.frombuffer(data, dtype=cell, count=count, offset=20)["value"].astype(
            native, copy=True
        )
    decoded = np.full(count, null, dtype=native)
    if wire.itemsize == 8:
        words = np.frombuffer(data, dtype=">i4", offset=20)
        headers = np.flatnonzero(words == 8)
        # Each cell has one length word and each present value adds two words.
        # Extra matches are payload bits, so only trust an exact count.
        if words.size == count + 2 * headers.size:
            if headers.size:
                payloads = np.ndarray(
                    words.size - 2, dtype=wire, buffer=data, offset=24, strides=(4,)
                )
                decoded[headers - 2 * np.arange(headers.size)] = payloads[headers]
            return decoded
    offset = 20
    for position in range(count):
        if struct.unpack_from(">i", data, offset)[0] >= 0:
            decoded[position] = np.frombuffer(data, dtype=wire, count=1, offset=offset + 4)[0]
            offset += wire.itemsize
        offset += 4
    return decoded


def fetch_channel_arrays(
    db: Session,
    channel_ids: Sequence[UUID],
    *,
    include_source_value: bool,
    no_instant: int,
) -> dict[UUID, DecodedChannelArrays]:
    """Read raw binary point arrays over psycopg's binary protocol and decode into NumPy."""
    if not channel_ids:
        return {}
    column_names = (
        (*_CORE_ARRAY_COLUMNS, "source_value") if include_source_value else _CORE_ARRAY_COLUMNS
    )
    query = sql.SQL("SELECT id, {} FROM measurement_channels WHERE id = ANY(%s)").format(
        sql.SQL(", ").join(sql.Identifier(name) for name in column_names)
    )
    connection = cast(psycopg.Connection, db.connection().connection.dbapi_connection)
    decoded: dict[UUID, DecodedChannelArrays] = {}
    with connection.cursor(binary=True) as cursor:
        for oid in _RAW_ARRAY_OIDS:
            cursor.adapters.register_loader(oid, _RawArrayBytesLoader)
        cursor.execute(query, (list(channel_ids),))
        for row in cursor:
            channel_id = row[0]
            times_wire, values_wire, rows_wire, instants_wire, quality_wire, conditions_wire = row[
                1:7
            ]
            source_wire = row[7] if include_source_value else None
            decoded[channel_id] = DecodedChannelArrays(
                time_hours=decode_binary_array(
                    times_wire, CHANNEL_ARRAY_DTYPES["time_hours"], np.float64, np.nan
                ),
                value=decode_binary_array(
                    values_wire, CHANNEL_ARRAY_DTYPES["value"], np.float64, np.nan
                ),
                row_index=decode_binary_array(
                    rows_wire, CHANNEL_ARRAY_DTYPES["row_index"], np.int64, 0
                ),
                instants=None
                if instants_wire is None
                else decode_binary_array(
                    instants_wire, CHANNEL_ARRAY_DTYPES["ts_utc"], np.int64, no_instant
                ),
                quality=None
                if quality_wire is None
                else decode_binary_array(
                    quality_wire, CHANNEL_ARRAY_DTYPES["quality"], np.int16, 0
                ),
                unavailable=None
                if conditions_wire is None
                else decode_binary_array(
                    conditions_wire,
                    CHANNEL_ARRAY_DTYPES["value_condition"],
                    np.int16,
                    _FINITE,
                )
                != _FINITE,
                source_value=None
                if source_wire is None
                else decode_binary_array(
                    source_wire, CHANNEL_ARRAY_DTYPES["source_value"], np.float64, np.nan
                ),
            )
    return decoded
