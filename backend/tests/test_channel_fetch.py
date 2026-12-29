"""Binary array decoding at the PostgreSQL channel boundary."""

import struct
from datetime import datetime, timezone
from uuid import uuid4

import numpy as np
import pytest
from sqlalchemy import text

from app.db.bulk import insert_models_in_batches
from app.db.database import SessionLocal
from app.models.domain import MeasurementType, Unit, Workspace
from app.services.channel_binary_arrays import decode_binary_array
from app.services.channel_fetch import NO_INSTANT, fetch_stored_channels
from tests.upload_fixtures import ingested_channel_source, measurement_channel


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
    for payload in (data, memoryview(data)):
        values = decode_binary_array(payload, np.dtype(">f8"), np.float64, np.nan)

        assert values.dtype == np.float64
        assert values.flags.owndata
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
        decode_binary_array(numbers, np.dtype(">f8"), np.float64, np.nan),
        [np.nan, -1.25, np.nan, 0, np.nan],
    )
    assert decode_binary_array(stamps, np.dtype(">i8"), np.int64, NO_INSTANT).tolist() == [
        -9223372036854775808,
        1000000,
        -9223372036854775808,
    ]
    assert decode_binary_array(codes, np.dtype(">i2"), np.int16, 0).tolist() == [2, 0, 1]


@pytest.mark.integration
def test_binary_copy_and_binary_fetch_round_trip_and_project_source_value(guarded_database):
    with SessionLocal() as db:
        workspace = Workspace(id=uuid4(), slug=f"bin-{uuid4().hex[:8]}", name="Binary IO")
        canonical = Unit(
            id=uuid4(), symbol=f"g/L-{uuid4().hex[:4]}", name="grams/L", unit_type="concentration"
        )
        source = Unit(
            id=uuid4(), symbol=f"mg/L-{uuid4().hex[:4]}", name="mg/L", unit_type="concentration"
        )
        metric = MeasurementType(
            id=uuid4(),
            code=f"bin-metric-{uuid4().hex[:8]}",
            name="Binary Metric",
            default_unit_id=canonical.id,
        )
        db.add_all([workspace, canonical, source, metric])
        db.flush()
        lineage = ingested_channel_source(db, workspace.id)
        row = measurement_channel(
            lineage,
            metric.id,
            unit_id=canonical.id,
            source_unit_id=source.id,
            unit_resolution="resolved",
            time_hours=[0.0, 1.5, 3.0],
            value=[1.0, float("nan"), 3.25],
            source_value=[1000.0, None, 3250.0],
            row_index=[0, 1, 2],
            ts_utc=[
                datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
                None,
                datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc),
            ],
            quality=[0, 1, 2],
            value_condition=[0, 1, 0],
            flag_detail={"1": [{"rule": "spike", "severity": "warning"}]},
            point_count=3,
            first_time_hours=0.0,
            last_time_hours=3.0,
            min_value=1.0,
            max_value=3.25,
            last_value=3.25,
        )
        insert_models_in_batches(db, [row])
        db.commit()

        full = fetch_stored_channels(
            db, workspace.id, run_ids=[lineage.run.id], include_source_value=True
        )
        projected = fetch_stored_channels(
            db, workspace.id, run_ids=[lineage.run.id], include_source_value=False
        )

    assert len(full) == 1 and len(projected) == 1
    ch_full, ch_proj = full[0], projected[0]
    np.testing.assert_array_equal(ch_full.time_hours, [0.0, 1.5, 3.0])
    np.testing.assert_array_equal(ch_full.value, [1.0, np.nan, 3.25])
    np.testing.assert_array_equal(ch_full.row_index, [0, 1, 2])
    np.testing.assert_array_equal(ch_full.quality, [0, 1, 2])
    np.testing.assert_array_equal(ch_full.unavailable, [False, True, False])
    assert ch_full.instants[1] == NO_INSTANT
    assert ch_full.instants[0] < ch_full.instants[2]
    assert ch_full.source_value is not None
    np.testing.assert_array_equal(ch_full.source_value, [1000.0, np.nan, 3250.0])
    assert ch_proj.source_value is None
    np.testing.assert_array_equal(ch_proj.value, ch_full.value)
    np.testing.assert_array_equal(ch_proj.instants, ch_full.instants)
