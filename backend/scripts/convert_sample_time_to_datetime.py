#!/usr/bin/env python3
"""Convert fermPlot sample CSVs from "Time (h)" columns to timestamp columns.

Usage:
  python backend/scripts/convert_sample_time_to_datetime.py \
    --input-dir backend/sample-data \
    --output-dir backend/sample-data-datetime \
    --start "2025-01-01T08:00:00Z"

Notes:
- Each "Time (h)" column (including duplicates like "Time (h).1") is replaced
  with an ISO 8601 timestamp computed as start + hours.
- Headers are renamed to "Timestamp", "Timestamp.1", "Timestamp.2" to reflect
  the new data type and avoid accidental parsing by the current CSVProcessor
  (which expects numeric hours when it sees "Time (h)").
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import List
import pandas as pd
import numpy as np
import re


def find_time_columns(columns: List[str]) -> List[int]:
    """Return indices of columns matching case-insensitive 'Time (h)' (dupes ok)."""
    time_cols = []
    pattern = re.compile(r"^\s*\ufeff?time\s*\(h\)(?:\.\d+)?\s*$", re.IGNORECASE)
    for idx, name in enumerate(columns):
        if pattern.match(str(name)):
            time_cols.append(idx)
    return time_cols


def convert_file(src: Path, dst: Path, start_ts: pd.Timestamp) -> None:
    """Convert matching time columns in one CSV file into ISO 8601 timestamps."""
    # Use utf-8-sig to gracefully handle a UTF-8 BOM if present
    df = pd.read_csv(src, encoding="utf-8-sig")

    time_col_idxs = find_time_columns(list(df.columns))

    if not time_col_idxs:
        # Nothing to do; write the file as-is to destination
        dst.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(dst, index=False)
        return

    # Prepare new columns list and data
    new_df = df.copy()

    # Build deterministic names for timestamp columns in the order they appear
    ts_names = []
    for i, _ in enumerate(time_col_idxs):
        ts_names.append("Timestamp" if i == 0 else f"Timestamp.{i}")

    # Convert each time column to ISO 8601 timestamps
    for i, col_idx in enumerate(time_col_idxs):
        col_name = new_df.columns[col_idx]
        series = new_df.iloc[:, col_idx]

        # Convert to timedeltas (hours) then to timestamps
        def _to_ts(val):
            if pd.isna(val):
                return np.nan
            try:
                hours = float(val)
            except Exception:
                return np.nan
            ts = start_ts + pd.to_timedelta(hours, unit="h")
            # Emit Zulu-formatted string
            return ts.tz_convert("UTC").isoformat().replace("+00:00", "Z")

        converted = series.map(_to_ts)
        # Assign to a new/renamed column
        new_df.rename(columns={col_name: ts_names[i]}, inplace=True)
        new_df[ts_names[i]] = converted

    # Write out
    dst.parent.mkdir(parents=True, exist_ok=True)
    new_df.to_csv(dst, index=False)


def main() -> None:
    """Convert all CSV files in a directory from time-hours to timestamps."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--input-dir",
        default="backend/sample-data",
        help="Input directory with CSVs",
    )
    parser.add_argument(
        "--output-dir",
        default="backend/sample-data-datetime",
        help="Output directory for converted CSVs",
    )
    parser.add_argument(
        "--start",
        default="2025-01-01T08:00:00Z",
        help="Arbitrary start datetime (ISO 8601)",
    )
    args = parser.parse_args()

    in_dir = Path(args.input_dir)
    out_dir = Path(args.output_dir)

    if not in_dir.exists():
        raise SystemExit(f"Input directory not found: {in_dir}")

    # Normalize and localize to UTC
    start_ts = pd.Timestamp(args.start)
    if start_ts.tzinfo is None:
        start_ts = start_ts.tz_localize("UTC")
    else:
        start_ts = start_ts.tz_convert("UTC")

    for src in sorted(in_dir.glob("*.csv")):
        dst = out_dir / src.name
        convert_file(src, dst, start_ts)
        print(f"Converted: {src.name} -> {dst.relative_to(Path.cwd())}")


if __name__ == "__main__":
    main()
