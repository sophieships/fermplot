"""Run Bundle v4 Shape E CSV validation for Workspace Bundle v1 archives."""

from __future__ import annotations

import csv
import io
import json
import zipfile

from .workspace_bundle_models import (
    CSV_MEMBER_HEADERS,
    SERIES_HEADER,
    TIMESERIES_HEADER,
)


def _check_csv_header(
    archive: zipfile.ZipFile,
    member: str,
    expected: tuple[str, ...],
    errors: list[str],
    *,
    count_rows: bool = False,
) -> int:
    try:
        with archive.open(member, "r") as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
            header = next(reader, None)
            if header is None or tuple(header) != expected:
                errors.append(f"{member}: CSV header mismatch")
                return 0
            if not count_rows:
                return 0
            rows = 0
            for line_no, row in enumerate(reader, start=2):
                if len(row) != len(expected):
                    errors.append(
                        f"{member}:{line_no}: expected {len(expected)} columns, got {len(row)}"
                    )
                    return rows
                if not row[0] or not row[1]:
                    errors.append(f"{member}:{line_no}: missing required sample id or sample_code")
                    return rows
                rows += 1
            return rows
    except (UnicodeDecodeError, csv.Error, KeyError) as exc:
        errors.append(f"{member}: unreadable CSV ({exc})")
        return 0


def _read_and_validate_series_csv(
    archive: zipfile.ZipFile,
    member: str,
    errors: list[str],
) -> dict[str, tuple[str, str]] | None:
    series_meta: dict[str, tuple[str, str]] = {}
    try:
        with archive.open(member, "r") as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
            header = next(reader, None)
            if header is None or tuple(header) != SERIES_HEADER:
                errors.append(f"{member}: CSV header mismatch")
                return None
            for line_no, row in enumerate(reader, start=2):
                if len(row) != len(SERIES_HEADER):
                    errors.append(
                        f"{member}:{line_no}: expected {len(SERIES_HEADER)} columns, got {len(row)}"
                    )
                    return None
                series_key = row[0]
                if not series_key:
                    errors.append(f"{member}:{line_no}: empty series_key")
                    return None
                if series_key in series_meta:
                    errors.append(f"{member}:{line_no}: duplicate series_key {series_key!r}")
                    return None
                try:
                    descriptor = json.loads(row[8])
                except ValueError as exc:
                    errors.append(f"{member}:{line_no}: invalid series_descriptor JSON ({exc})")
                    return None
                if not isinstance(descriptor, dict):
                    errors.append(f"{member}:{line_no}: series_descriptor must be a JSON object")
                    return None
                series_meta[series_key] = (row[1], row[3])
    except (UnicodeDecodeError, csv.Error, KeyError) as exc:
        errors.append(f"{member}: unreadable CSV ({exc})")
        return None
    return series_meta


def _validate_timeseries_csv(
    archive: zipfile.ZipFile,
    member: str,
    series_meta: dict[str, tuple[str, str]] | None,
    errors: list[str],
) -> None:
    try:
        with archive.open(member, "r") as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
            header = next(reader, None)
            if header is None or tuple(header) != TIMESERIES_HEADER:
                errors.append(f"{member}: CSV header mismatch")
                return
            if series_meta is None:
                return
            for line_no, row in enumerate(reader, start=2):
                if len(row) != len(TIMESERIES_HEADER):
                    errors.append(
                        f"{member}:{line_no}: expected {len(TIMESERIES_HEADER)} columns, "
                        f"got {len(row)}"
                    )
                    return
                series_key = row[0]
                expected_meta = series_meta.get(series_key)
                if expected_meta is None:
                    errors.append(
                        f"{member}:{line_no}: unknown series_key {series_key!r} not in series.csv"
                    )
                    return
                if (row[1], row[2]) != expected_meta:
                    errors.append(
                        f"{member}:{line_no}: series_key {series_key!r} "
                        "variable_code/unit mismatch with series.csv"
                    )
                    return
    except (UnicodeDecodeError, csv.Error, KeyError) as exc:
        errors.append(f"{member}: unreadable CSV ({exc})")


def verify_run_csvs(
    archive: zipfile.ZipFile,
    prefix: str,
    rel_members: set[str],
    errors: list[str],
) -> int:
    """Verify Run Bundle v4 Shape E CSV headers, series integrity, and return sample row count."""
    series_meta: dict[str, tuple[str, str]] | None = None
    if "series.csv" in rel_members:
        series_meta = _read_and_validate_series_csv(archive, f"{prefix}/series.csv", errors)
    if "timeseries.csv" in rel_members:
        _validate_timeseries_csv(archive, f"{prefix}/timeseries.csv", series_meta, errors)
    sample_count = 0
    if "samples.csv" in rel_members:
        sample_count = _check_csv_header(
            archive,
            f"{prefix}/samples.csv",
            CSV_MEMBER_HEADERS["samples.csv"],
            errors,
            count_rows=True,
        )
    for csv_name in ("assays.csv", "events.csv", "phases.csv"):
        if csv_name in rel_members:
            _check_csv_header(archive, f"{prefix}/{csv_name}", CSV_MEMBER_HEADERS[csv_name], errors)
    return sample_count
