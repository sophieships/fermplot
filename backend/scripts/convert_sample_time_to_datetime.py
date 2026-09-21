#!/usr/bin/env python3
"""Convert sample CSVs' "Time (h)" columns to ISO 8601 "Timestamp" columns (start + hours).

The header rename keeps CSVProcessor from parsing them as numeric hours.
Usage: python backend/scripts/convert_sample_time_to_datetime.py --input-dir DIR
    --output-dir DIR --start ISO8601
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
    df = pd.read_csv(src, encoding="utf-8-sig")

    time_col_idxs = find_time_columns(list(df.columns))

    if not time_col_idxs:
        dst.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(dst, index=False)
        return

    new_df = df.copy()

    ts_names = []
    for i, _ in enumerate(time_col_idxs):
        ts_names.append("Timestamp" if i == 0 else f"Timestamp.{i}")

    for i, col_idx in enumerate(time_col_idxs):
        col_name = new_df.columns[col_idx]
        series = new_df.iloc[:, col_idx]

        def _to_ts(val):
            if pd.isna(val):
                return np.nan
            try:
                hours = float(val)
            except (TypeError, ValueError):
                return np.nan
            ts = start_ts + pd.to_timedelta(hours, unit="h")
            return ts.tz_convert("UTC").isoformat().replace("+00:00", "Z")

        converted = series.map(_to_ts)
        new_df.rename(columns={col_name: ts_names[i]}, inplace=True)
        new_df[ts_names[i]] = converted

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
