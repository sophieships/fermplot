"""Download the public intake file set, verify it, and report what the parsers make of it.

``intake_public_set.jsonl`` names each file's source, deposit, licence, size and SHA-256.
Files land in an ignored directory and are read only as bytes. A file whose size or digest
differs from the ledger's is deleted and reported as refused. ``make intake-public-set``
runs it under ``python -I``; it never runs in CI.

``intake_public_workbooks.jsonl`` names every sheet of the ledger's workbooks with the
profile in ``intake_public_profiles/`` it is read under, or why no profile fits it; a sheet
of several vessels is named once for each, under a profile that selects its series. The
profiles are fermPlot's own, written for this report. For each profile the report says
whether the workbook proposer drafted its table, or a person moves the draft to it: to
another sheet of the drafted sheet's group, or to a table the table question offers.
"""

from __future__ import annotations

import http.client
import json
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

# `python -I` keeps the working and script directories off sys.path, so no downloaded file
# can shadow a module; the backend root is added by its absolute path instead.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.csv_processor import CSVProcessor
from app.core.digests import Sha256Stream
from app.core.layout_profile.executor import execute
from app.core.layout_profile.grammar import LayoutProfile, WorkbookContainer, parse_profile
from app.core.layout_profile.proposal import answer
from app.core.layout_profile.proposer import propose
from app.core.layout_profile.refusal import LayoutRefusal
from app.core.layout_profile.workbook_proposer import propose_workbook
from app.core.layout_profile.workbook_survey import Survey, survey_workbook
from tests.layout_profile_fixtures import reach

BACKEND_DIR = Path(__file__).resolve().parents[1]
LEDGER = Path(__file__).with_name("intake_public_set.jsonl")
SHEETS = Path(__file__).with_name("intake_public_workbooks.jsonl")
PROFILES = Path(__file__).with_name("intake_public_profiles")
DOWNLOAD_DIR = BACKEND_DIR / "generated-data" / "intake-public-set"
CHUNK_BYTES = 1 << 16
TIMEOUT_S = 120
USER_AGENT = "sample-fetch/1.0"


@dataclass(frozen=True)
class Sample:
    """One ledger entry: a public file and the facts it is verified against."""

    file: str
    licence: str
    source_url: str
    deposit: str
    bytes: int
    sha256: str


@dataclass(frozen=True)
class SheetPlan:
    """One sheet of a ledger workbook, or one series of it, and its profile or why it has none.

    Attributes:
        file: The workbook's ledger file name.
        sheet: The sheet's name.
        profile: The profile that reads the sheet, or None.
        unprofiled: Why no profile fits the sheet, when there is none.
    """

    file: str
    sheet: str
    profile: LayoutProfile | None
    unprofiled: str | None = None


class Refused(ValueError):
    """A download that does not match its ledger entry."""


def read_ledger(path: Path = LEDGER) -> list[Sample]:
    """Return the ledger's entries.

    Raises:
        ValueError: When an entry's file name leaves the download directory or its source
            is not an https address.
    """
    samples = []
    for line in path.read_text().splitlines():
        entry = json.loads(line)
        sample = Sample(**{name: entry[name] for name in Sample.__dataclass_fields__})
        name = PurePosixPath(sample.file)
        if name.is_absolute() or ".." in name.parts:
            raise ValueError(f"ledger file name {sample.file!r} leaves the download directory")
        if not sample.source_url.startswith("https://"):
            raise ValueError(f"ledger source {sample.source_url!r} is not https")
        samples.append(sample)
    return samples


def read_sheets(path: Path = SHEETS, profiles: Path = PROFILES) -> list[SheetPlan]:
    """Return every ledger workbook sheet with the profile it is read under.

    Raises:
        ValueError: When an entry names both a profile and a reason, or neither, or names a
            profile that reads another sheet or a profile file outside ``profiles``.
        LayoutRefusal: ``layout_profile_invalid`` when a profile is not grammar 1.
    """
    plans = []
    for line in path.read_text().splitlines():
        entry = json.loads(line)
        file, sheet, name = entry["file"], entry["sheet"], entry.get("profile")
        if (name is None) == ("unprofiled" not in entry):
            raise ValueError(f"sheet {sheet!r} of {file!r} needs a profile or a reason, not both")
        if name is None:
            plans.append(SheetPlan(file, sheet, None, entry["unprofiled"]))
            continue
        if PurePosixPath(name).name != name:
            raise ValueError(f"profile {name!r} is not a file in {profiles}")
        profile = parse_profile((profiles / name).read_bytes())
        container = profile.container
        if not isinstance(container, WorkbookContainer) or container.sheet != sheet:
            raise ValueError(f"profile {name!r} does not read sheet {sheet!r}")
        plans.append(SheetPlan(file, sheet, profile))
    return plans


def _require_ignored(directory: Path) -> None:
    probe = directory / ".git-ignore-probe"
    ignored = subprocess.run(
        ["git", "check-ignore", "--quiet", "--", str(probe)], cwd=BACKEND_DIR, check=False
    )
    if ignored.returncode != 0:
        raise SystemExit(f"refusing to download: {directory} is not ignored by git")


def _digest(path: Path) -> str:
    stream = Sha256Stream()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            stream.update(chunk)
    return stream.hexdigest()


def fetch(sample: Sample, directory: Path = DOWNLOAD_DIR) -> Path:
    """Return the verified local copy of a sample, downloading it unless one is there.

    Raises:
        Refused: When the download's size or SHA-256 differs from the ledger's; the
            download is deleted.
    """
    target = directory / sample.file
    if target.exists() and target.stat().st_size == sample.bytes:
        if _digest(target) == sample.sha256:
            return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    stream = Sha256Stream()
    size = 0
    request = urllib.request.Request(sample.source_url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response, partial.open("wb") as out:
        while (chunk := response.read(CHUNK_BYTES)) and size <= sample.bytes:
            size += len(chunk)
            stream.update(chunk)
            out.write(chunk)
    digest = stream.hexdigest()
    if size != sample.bytes or digest != sample.sha256:
        partial.unlink()
        target.unlink(missing_ok=True)
        raise Refused(f"{size} bytes with SHA-256 {digest}; the ledger says {sample.bytes} bytes")
    partial.replace(target)
    return target


def plain_parser(path: Path) -> str:
    """Return what today's plain CSV parser makes of a file: its records or its refusal code."""
    result = CSVProcessor(require_db=False).parse_to_raw(str(path))
    if result["success"]:
        return f"{len(result['raw_records'])} records"
    return f"refused `{result.get('error_code')}`"


def proposer(path: Path) -> str:
    """Return what the layout proposer makes of a file: a refusal, its questions or records.

    For a workbook it first names the sheet and header row the proposer drafted from.
    """
    data = path.read_bytes()
    drafted = ""
    try:
        if path.suffix.lower() == ".xlsx":
            draft = propose_workbook(data, survey_workbook(data))
            proposal, top = draft.proposal, draft.candidate.header_row + 1
            rows = f"row {top}" if draft.candidate.header_rows == 1 else f"rows {top}–{top + 1}"
            drafted = f"drafts {_table_text(draft.sheet)!r}, header in {rows}; "
        else:
            proposal = propose(data)
        if not proposal.questions:
            result = execute(data, answer(proposal, {}), timezone="UTC")
            if not result["success"]:
                return f"{drafted}no question; refused `{result.get('error_code')}`"
            return f"{drafted}no question; {len(result['raw_records'])} records"
    except LayoutRefusal as refusal:
        reason = refusal.context.get("reason")
        return f"refused `{refusal.code}`" + (f" ({reason})" if reason else "")
    counts = (
        (q.kind, len(q.options if q.kind == "table" else q.columns)) for q in proposal.questions
    )
    asked = (f"{kind} ({count})" for kind, count in counts)
    return drafted + "asks " + ", ".join(asked)


def _table_text(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def workbook_reader(data: bytes, plan: SheetPlan) -> str:
    """Return what the workbook reader makes of one sheet: its records or its refusal.

    A read is its records and how many of the columns they came from state a unit. A
    refusal is its code, the rule the cell broke or the reason, and the cell it names.
    """
    if plan.profile is None:
        return f"no profile: {plan.unprofiled}"
    result = execute(data, plan.profile, timezone="UTC")
    if result["success"]:
        records = result["raw_records"]
        columns = {record["column_position"] for record in records}
        stated = {record["column_position"] for record in records if record["unit_raw"]}
        return f"read: {len(records)} records; {len(stated)} of {len(columns)} columns state a unit"
    context = result.get("error_context") or {}
    rule = context.get("rule") or result.get("error") or ""
    cell = context.get("cell")
    where = f" at {cell}" if cell and cell not in rule else ""
    return f"refused `{result.get('error_code')}`: {_table_text(rule + where)}"


def reached(data: bytes, survey: Survey | LayoutRefusal, plan: SheetPlan) -> str:
    """Return how a person reaches a profile's table from the workbook proposer's draft."""
    if plan.profile is None:
        return ""
    if isinstance(survey, LayoutRefusal):
        return f"refused `{survey.code}`"
    container = plan.profile.container
    found = survey.sheet(container.sheet) if isinstance(container, WorkbookContainer) else None
    if found is not None and found.kind != "worksheet":
        return f"no table: a {found.kind} tab"
    how, drafted = reach(data, survey, plan.profile)
    return f"refused `{drafted.code}`" if isinstance(drafted, LayoutRefusal) else how


def _survey(data: bytes) -> Survey | LayoutRefusal:
    try:
        return survey_workbook(data)
    except LayoutRefusal as refusal:
        return refusal


def _report_workbooks(plans: list[SheetPlan], paths: dict[str, Path]) -> None:
    print()
    print("| Workbook | Sheet | Series | Workbook reader | Table reached |")
    print("| --- | --- | --- | --- | --- |")
    surveys: dict[str, Survey | LayoutRefusal] = {}
    for plan in plans:
        path = paths.get(plan.file)
        outcome = table = "not verified"
        if path is not None:
            data = path.read_bytes()
            survey = surveys.setdefault(plan.file, _survey(data))
            outcome, table = workbook_reader(data, plan), reached(data, survey, plan)
        name = PurePosixPath(plan.file).name
        series = plan.profile.series if plan.profile else None
        select = "" if series is None else _table_text(series.select)
        row = f"| {name} | {_table_text(plan.sheet)} | {select} | {outcome} | {table} |"
        print(row, flush=True)


def main() -> int:
    """Fetch every ledger file, print the per-file and per-sheet tables, return the status."""
    _require_ignored(DOWNLOAD_DIR)
    plans = read_sheets()
    print("| File | Licence | Bytes | Download | Plain CSV parser | Proposer |")
    print("| --- | --- | ---: | --- | --- | --- |")
    failed = 0
    paths: dict[str, Path] = {}
    for sample in read_ledger():
        try:
            path = fetch(sample)
        except Refused as exc:
            failed += 1
            print(f"| {sample.file} | {sample.licence} | {sample.bytes} | refused: {exc} | | |")
            continue
        except (OSError, http.client.HTTPException) as exc:
            failed += 1
            print(f"| {sample.file} | {sample.licence} | {sample.bytes} | failed: {exc} | | |")
            continue
        paths[sample.file] = path
        row = f"| {sample.file} | {sample.licence} | {sample.bytes} | verified |"
        print(f"{row} {plain_parser(path)} | {proposer(path)} |", flush=True)
    _report_workbooks(plans, paths)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
