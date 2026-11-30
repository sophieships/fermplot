"""The public intake file set keeps only verified downloads and reads each workbook sheet."""

import json
from pathlib import Path

import pytest

from app.core.digests import sha256_hex
from app.core.layout_profile.grammar import canonical_json
from scripts.intake_public_set import (
    PROFILES,
    SHEETS,
    Refused,
    Sample,
    SheetPlan,
    fetch,
    plain_parser,
    read_ledger,
    read_sheets,
    workbook_reader,
)
from tests.layout_profile_fixtures import HOURS, value
from tests.workbook_fixtures import ELAPSED, Cell, one_sheet, sheet_profile


def _sample(source: Path, *, sha256: str, size: int) -> Sample:
    return Sample(
        file="deposit/export.csv",
        licence="CC0-1.0",
        source_url=source.as_uri(),
        deposit="example deposit",
        bytes=size,
        sha256=sha256,
    )


def test_a_download_matching_the_ledger_is_kept(tmp_path: Path) -> None:
    """A file whose size and SHA-256 match lands at its ledger name."""
    source = tmp_path / "source.csv"
    source.write_bytes(b"Time (h),pH\r\n0.0,7.0\r\n")
    sample = _sample(source, sha256=sha256_hex(source.read_bytes()), size=source.stat().st_size)

    kept = fetch(sample, tmp_path / "downloads")

    assert kept == tmp_path / "downloads" / "deposit" / "export.csv"
    assert kept.read_bytes() == source.read_bytes()


def test_a_download_whose_digest_differs_is_refused_and_deleted(tmp_path: Path) -> None:
    """A file whose SHA-256 differs from the ledger's is refused and nothing is left behind."""
    source = tmp_path / "source.csv"
    source.write_bytes(b"Time (h),pH\r\n0.0,7.0\r\n")
    sample = _sample(source, sha256=sha256_hex(b"other bytes"), size=source.stat().st_size)

    with pytest.raises(Refused):
        fetch(sample, tmp_path / "downloads")

    assert [path for path in (tmp_path / "downloads").rglob("*") if path.is_file()] == []


def test_a_ledger_name_outside_the_download_directory_is_rejected(tmp_path: Path) -> None:
    """A ledger entry whose file name climbs out of the download directory is rejected."""
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(
        '{"file": "../escape.csv", "licence": "MIT", "source_url": "https://example.org/a",'
        ' "deposit": "d", "bytes": 1, "sha256": "00"}\n'
    )

    with pytest.raises(ValueError, match="leaves the download directory"):
        read_ledger(ledger)


def test_the_plain_reader_reports_the_number_of_readings(write_csv) -> None:
    path = write_csv("Time (h),pH,DO (%)\n0,7.10,\n1,NA,40.0\n2\n")

    assert plain_parser(Path(path)) == "2 records"


def test_every_ledger_workbook_sheet_has_a_committed_profile_or_a_reason() -> None:
    """Each sheet entry names a ledger workbook, and every committed profile reads a sheet."""
    plans = read_sheets()
    workbooks = {sample.file for sample in read_ledger() if sample.file.endswith(".xlsx")}

    assert {plan.file for plan in plans} == workbooks
    assert all((plan.profile is None) == bool(plan.unprofiled) for plan in plans)
    entries = [json.loads(line) for line in SHEETS.read_text().splitlines()]
    named = {entry["profile"] for entry in entries if "profile" in entry}
    assert named == {path.name for path in PROFILES.glob("*.json")}


def test_a_sheet_whose_profile_reads_another_sheet_is_rejected(tmp_path: Path) -> None:
    """A sheet entry whose profile names a different sheet is rejected, not read."""
    (tmp_path / "elapsed.json").write_text(canonical_json(ELAPSED))
    sheets = tmp_path / "sheets.jsonl"
    entry = {"file": "deposit/book.xlsx", "sheet": "Vessel 2", "profile": "elapsed.json"}
    sheets.write_text(json.dumps(entry) + "\n")

    with pytest.raises(ValueError, match="does not read sheet 'Vessel 2'"):
        read_sheets(sheets, tmp_path)


def test_the_workbook_reader_reports_its_records_or_the_cell_it_refused() -> None:
    """A read sheet reports its records and stated units; a refused one its code, rule and cell."""
    plan = SheetPlan("deposit/book.xlsx", "Vessel 1", ELAPSED)
    in_header = sheet_profile(["Time (h)", "pH", "DO (%)"], [HOURS, value(), value()])
    rows = [["Time (h)", "pH", "DO (%)"], [0.0, 7.0, 40.0], [1.0, 7.1, 38.5]]
    uncached = Cell(formula="A3*0")

    read = workbook_reader(one_sheet(rows), SheetPlan("deposit/book.xlsx", "Vessel 1", in_header))
    refused = workbook_reader(one_sheet([["Time (h)", "pH"], [0.0, 7.0], [1.0, uncached]]), plan)
    unprofiled = workbook_reader(b"", SheetPlan("deposit/book.xlsx", "Readme", None, "no time"))

    assert read == "read: 4 records; 1 of 2 columns state a unit"
    assert refused == (
        "refused `layout_formula_uncached`: is a formula with no cached value at 'Vessel 1'!B3"
    )
    assert unprofiled == "no profile: no time"
