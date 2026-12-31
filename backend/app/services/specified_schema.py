"""Compile a named-column export into one reviewed, immutable table interpretation."""

import re
from pathlib import Path
from threading import Event

from pydantic import ValidationError
from rapidfuzz.distance import DamerauLevenshtein
from sqlalchemy.orm import Session

from app.auth import active_workspace
from app.core.layout_profile import (
    DelimitedContainer,
    Elapsed,
    Header,
    LayoutRefusal,
    NumberFormat,
    TimeColumn,
    Timestamp,
    ValueColumn,
    WorkbookContainer,
    schema_header,
)
from app.core.profiled_table import StoredTable
from app.kernel.refusals import Refusal, RefusalKind
from app.models.domain import StagedSourceFile
from app.schemas.auth import Principal
from app.schemas.channel_rules import CHANNEL_NAME_CHARS, CHANNEL_RULES_MAX, MetricRule
from app.schemas.source_files import (
    SpecifiedSchemaColumn,
    SpecifiedSchemaRequest,
    SpecifiedSchemaReview,
    SpecifiedSchemaUpload,
)
from app.services.channel_rules import pin_rules
from app.services.csv_reader import BOM
from app.services.ingestion_failure_messages import safe_failure_message
from app.services.schema_columns import match_columns
from app.services.source_file_preview import admit_size, read_staged_file
from app.services.source_preview_jobs import verified_result
from app.services.staged_source_files import StagedBytes, visible_staged_file

SCHEMA_EXTENSIONS = (".csv", ".xlsx")
_CLOCK = re.compile(r"Time\s*(?:\[\s*(h|min|s|d)\s*\]|\(\s*(h|min|s|d)\s*\))")
_CLOCK_PROBLEM = (
    "Include exactly one Timestamp or Time [h], Time [min], Time [s] or Time [d] column."
)


def _clock(header: list[str], corrections: dict[str, str]) -> dict[int, TimeColumn]:
    found = {}
    for i, name in enumerate(header):
        clean = corrections.get(name, name).lstrip(BOM).strip()
        if clean == "Timestamp":
            found[i] = TimeColumn(role="time", time=Timestamp(kind="timestamp", format="iso8601"))
        elif matched := _CLOCK.fullmatch(clean):
            unit = matched[1] or matched[2]
            found[i] = TimeColumn(
                role="time", time=Elapsed.model_validate({"kind": "elapsed", "unit": unit})
            )
    return found


def _clock_suggestion(header: list[str]) -> SpecifiedSchemaColumn | None:
    """Correct one clock name only when its encoding and scale are unambiguous."""
    candidates = []
    for name in header:
        clean = name.lstrip(BOM).strip()
        if DamerauLevenshtein.distance(clean, "Timestamp", score_cutoff=1) == 1:
            candidates.append((name, "Timestamp"))
        elif match := re.fullmatch(r"([A-Za-z]+)\s*\[\s*(h|min|s|d)\s*\]", clean):
            if DamerauLevenshtein.distance(match[1], "Time", score_cutoff=1) == 1:
                candidates.append((name, f"Time [{match[2]}]"))
    if len(candidates) != 1:
        return None
    original, suggested = candidates[0]
    return SpecifiedSchemaColumn(header=original, matched=False, suggestion=suggested)


def _table(header: list[str], sheet: str | None, corrections: dict[str, str]) -> StoredTable:
    clocks = _clock(header, corrections)
    if len(clocks) != 1:
        raise Refusal(RefusalKind.INVALID, "specified_schema_invalid")
    position = next(iter(clocks))
    value = ValueColumn(role="value", time_column=position)
    return StoredTable(
        grammar_version=1,
        container=(
            DelimitedContainer(kind="delimited", encoding="utf-8", delimiter="comma")
            if sheet is None
            else WorkbookContainer(kind="workbook", sheet=sheet, header_rows=1)
        ),
        header=Header(find=tuple(header)),
        units="in_header",
        header_corrections=corrections,
        number=NumberFormat(decimal="."),
        columns=tuple(clocks.get(i, value) for i in range(len(header))),
        shape="wide",
        target="timeseries",
    )


def review_schema(
    db: Session, row: StagedSourceFile, path: Path, body: SpecifiedSchemaRequest, *, stop: Event
) -> SpecifiedSchemaReview:
    """Bind exact columns or explicitly accepted suggestions against this staged export."""
    review = SpecifiedSchemaReview(
        sheets=[], sheet=body.sheet, columns=[], problem=None, preview=None, upload=None
    )
    if not row.original_name.lower().endswith(SCHEMA_EXTENSIONS):
        return review.model_copy(update={"problem": "Choose a CSV or XLSX file."})
    try:
        workbook = row.original_name.lower().endswith(".xlsx")
        admit_size(row, "workbook" if workbook else "delimited")
        sheets, sheet, header = schema_header(
            path.read_bytes(), workbook=workbook, sheet=body.sheet
        )
        review = review.model_copy(update={"sheets": sheets, "sheet": sheet})
    except LayoutRefusal as exc:
        return review.model_copy(update={"problem": safe_failure_message(exc.code, exc.context)})
    if len(review.sheets) > 1 and review.sheet is None:
        return review
    if not 2 <= len(header) <= CHANNEL_RULES_MAX + 1 or any(
        not name or len(name) > CHANNEL_NAME_CHARS or "\x00" in name for name in header
    ):
        return review.model_copy(
            update={"problem": "Name the time and measurement columns in the first row."}
        )
    if len(set(header)) != len(header):
        return review.model_copy(update={"problem": "Give every column a different header."})
    corrections: dict[str, str] = {}
    clocks = _clock(header, corrections)
    if not clocks:
        offered = _clock_suggestion(header)
        if offered is not None and offered.suggestion is not None:
            if body.corrections.get(offered.header) != offered.suggestion:
                return review.model_copy(update={"columns": [offered], "problem": _CLOCK_PROBLEM})
            corrections[offered.header] = offered.suggestion
            clocks = _clock(header, corrections)
    if len(clocks) != 1:
        return review.model_copy(update={"problem": _CLOCK_PROBLEM})
    names = [name for i, name in enumerate(header) if i not in clocks]
    matches = match_columns(db, names)
    rules: dict[str, MetricRule] = {}
    for name, match in zip(names, matches, strict=True):
        accepted = body.corrections.get(name) == match.suggestion
        if match.rule is not None and accepted:
            rules[name] = match.rule
            if match.suggestion is not None:
                corrections[name] = match.suggestion
        review.columns.append(
            SpecifiedSchemaColumn(
                header=name,
                matched=name in rules,
                suggestion=None if accepted else match.suggestion,
            )
        )
    if len(rules) != len(names) or corrections != body.corrections:
        return review.model_copy(update={"problem": "Check the marked column names and units."})
    if len({r.metric_id for r in rules.values()}) != len(rules):
        return review.model_copy(update={"problem": "Use one column per measurement."})
    profile = _table(header, review.sheet, corrections)
    channels = pin_rules(db, rules)
    preview = read_staged_file(db, row, path, profile, body.timezone, channels, stop=stop).preview
    upload = None
    if preview.refusal is None:
        upload = SpecifiedSchemaUpload(
            header=header,
            sheet=review.sheet,
            channels=channels,
            corrections=corrections,
            preview_digest=preview.preview_digest,
        )
    return review.model_copy(update={"preview": preview, "upload": upload})


def parse_schema(raw: str) -> tuple[SpecifiedSchemaUpload, StoredTable]:
    """Build the request identity before checking for a previously committed receipt."""
    try:
        upload = SpecifiedSchemaUpload.model_validate_json(raw)
        layout = _table(upload.header, upload.sheet, upload.corrections)
    except ValidationError as exc:
        raise Refusal(RefusalKind.INVALID, "specified_schema_invalid") from exc
    return upload, layout.model_copy(
        update={
            "specified_schema": upload.model_dump(
                mode="json", exclude={"sheet", "header", "corrections"}
            )
        }
    )


def verify_schema(
    db: Session,
    actor: Principal,
    schema: SpecifiedSchemaUpload,
    staged: StagedBytes | None,
    timezone: str | None,
) -> None:
    """Require the same file, corrected headers, rules and preview at promotion."""
    if staged is None or timezone is None:
        raise Refusal(RefusalKind.INVALID, "specified_schema_invalid")
    row = visible_staged_file(db, active_workspace(actor).id, staged.id)
    body = SpecifiedSchemaRequest(
        timezone=timezone, sheet=schema.sheet, corrections=schema.corrections
    )
    result = verified_result(db, actor, row, body.model_dump(mode="json"))
    assert result.result is not None
    checked = SpecifiedSchemaReview.model_validate_json(result.result)
    if checked.upload != schema:
        raise Refusal(RefusalKind.CONFLICT, "preview_digest_mismatch")
