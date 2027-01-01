"""Run Bundle Shape E CSV validation for Workspace Bundle archives."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from itertools import count
from threading import Lock
from typing import IO

from ._digests import load_digests
from .workspace_bundle_models import (
    ASSAYS_HEADER,
    ASSAYS_HEADER_V4,
    CSV_MEMBER_HEADERS,
    SERIES_HEADER,
    TIMESERIES_HEADER,
    WORKSPACE_BUNDLE_MAX_BYTES,
)

_FIELD_LIMIT_LOCK = Lock()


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


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")


def _is_canonical_structure(text: str) -> bool:
    digests = load_digests()
    try:
        value = json.loads(text, parse_constant=_refuse_constant)
        spelling = digests.canonical_bytes(value, digests.ASCII_SPACED)
    except (ValueError, RecursionError):
        return False
    return isinstance(value, (dict, list)) and spelling == text.encode()


@contextmanager
def _whole_archive_field_limit() -> Generator[None, None, None]:
    # A structured value can pass csv's 128 KiB field limit; the archive budget bounds it.
    with _FIELD_LIMIT_LOCK:
        previous = csv.field_size_limit(WORKSPACE_BUNDLE_MAX_BYTES)
        try:
            yield
        finally:
            csv.field_size_limit(previous)


def iter_assay_rows(
    raw: IO[bytes], member: str, run_bundle_format_version: int
) -> Iterator[dict[str, str]]:
    """Yield each ``assays.csv`` row once it matches its run bundle format.

    Raises:
        ValueError: The header, a row's width or a ``value_json`` cell breaks the format.
    """
    expected = ASSAYS_HEADER_V4 if run_bundle_format_version == 4 else ASSAYS_HEADER
    reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))
    if tuple(next(reader, ())) != expected:
        raise ValueError(f"{member}: CSV header mismatch")
    for line_no in count(2):
        # The limit is process-wide, so it is not held while a caller has the row.
        with _whole_archive_field_limit():
            cells = next(reader, None)
        if cells is None:
            return
        if len(cells) != len(expected):
            raise ValueError(
                f"{member}:{line_no}: expected {len(expected)} columns, got {len(cells)}"
            )
        row = dict(zip(expected, cells, strict=True))
        value_json = row.get("value_json", "")
        if value_json and not _is_canonical_structure(value_json):
            raise ValueError(
                f"{member}:{line_no}: value_json must be a canonical JSON object or array"
            )
        yield row


def _validate_assays_csv(
    archive: zipfile.ZipFile, member: str, run_bundle_format_version: int, errors: list[str]
) -> None:
    try:
        with archive.open(member, "r") as raw:
            for _row in iter_assay_rows(raw, member, run_bundle_format_version):
                pass
    except (UnicodeDecodeError, csv.Error, KeyError) as exc:
        errors.append(f"{member}: unreadable CSV ({exc})")
    except ValueError as exc:
        errors.append(str(exc))


def verify_run_csvs(
    archive: zipfile.ZipFile,
    prefix: str,
    rel_members: set[str],
    errors: list[str],
    *,
    run_bundle_format_version: int,
) -> int:
    """Verify Run Bundle Shape E CSV headers, series integrity, and return sample row count."""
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
    if "assays.csv" in rel_members:
        _validate_assays_csv(archive, f"{prefix}/assays.csv", run_bundle_format_version, errors)
    for csv_name in ("endpoints.csv", "events.csv", "phases.csv"):
        if csv_name in rel_members:
            _check_csv_header(archive, f"{prefix}/{csv_name}", CSV_MEMBER_HEADERS[csv_name], errors)
    return sample_count
