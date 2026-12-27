"""Binary array decoding at the PostgreSQL channel boundary."""

import struct

import numpy as np
import pytest
from sqlalchemy import text

from app.db.database import SessionLocal
from app.services.channel_fetch import NO_INSTANT, _decoded


@pytest.mark.parametrize(
    "bits",
    [
        [],
        [None],
        [None] * 17,
        [0, 0x8000000000000000, 1, 0x7FEFFFFFFFFFFFFF],
        [None, 1, 2, 3, None, 4, 5, None],
        [1, None, 2, None, 3, None],
        [None, 0x7FF8000000000012, 0xFFFFFFFFFFFFFFFF, None],
        [8, None, 0x00000008FFFFFFFF, 0xFFFFFFFF00000008, None, 0x0000000800000008],
    ],
)
def test_float_array_preserves_payloads_and_positions(bits):
    header = struct.pack(">iii", int(bool(bits)), int(None in bits), 701)
    if bits:
        header += struct.pack(">ii", len(bits), 1)
    data = header + b"".join(
        struct.pack(">i", -1) if value is None else struct.pack(">iQ", 8, value) for value in bits
    )
    values = _decoded(data, np.dtype(">f8"), np.float64, np.nan)

    assert values.dtype == np.float64
    assert values.view(np.uint64).tolist() == [
        0x7FF8000000000000 if value is None else value for value in bits
    ]


@pytest.mark.integration
def test_nullable_arrays_from_postgres_use_the_field_sentinel(guarded_database):
    with SessionLocal() as db:
        numbers, stamps, codes = db.execute(
            text(
                "SELECT array_send(ARRAY[NULL, -1.25, 'NaN', 0, NULL]::float8[]), "
                "array_send(ARRAY[NULL, '2000-01-01 00:00:01Z', NULL]::timestamptz[]), "
                "array_send(ARRAY[2, NULL, 1]::smallint[])"
            )
        ).one()

    np.testing.assert_array_equal(
        _decoded(numbers, np.dtype(">f8"), np.float64, np.nan),
        [np.nan, -1.25, np.nan, 0, np.nan],
    )
    assert _decoded(stamps, np.dtype(">i8"), np.int64, NO_INSTANT).tolist() == [
        -9223372036854775808,
        1000000,
        -9223372036854775808,
    ]
    assert _decoded(codes, np.dtype(">i2"), np.int16, 0).tolist() == [2, 0, 1]
