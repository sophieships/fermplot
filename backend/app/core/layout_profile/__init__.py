"""Public interface for defining and reading file layouts."""

from app.core.layout_profile.adaptation import Adaptation, kept_rules
from app.core.layout_profile.admission import DELIMITED_EXTENSIONS, WORKBOOK_EXTENSIONS, admit_name
from app.core.layout_profile.blocks import Blocks, ReadBlock
from app.core.layout_profile.cells import CellRejected, read_result, read_value, trailing_unit
from app.core.layout_profile.clock_review import RecordingClock, outside_window
from app.core.layout_profile.columns import (
    METRIC_CODE_CHARS,
    UNIT_CHARS,
    Column,
    Elapsed,
    ElapsedHms,
    ElapsedUnit,
    IdentifierColumn,
    NumberFormat,
    SeriesKeyColumn,
    TagColumn,
    TimeColumn,
    TimeEncoding,
    Timestamp,
    UnitColumn,
    UnreadColumn,
    ValueColumn,
)
from app.core.layout_profile.container import NUL, decode, nul_refusal, split_lines
from app.core.layout_profile.events import EventColumns, EventRow, event_table
from app.core.layout_profile.executor import MAX_RECORDS, execute, read_file
from app.core.layout_profile.fingerprint import draft_signature, fingerprint_layout, signature
from app.core.layout_profile.grammar import (
    MAX_SHEET_NAME_CHARS,
    Container,
    DelimitedContainer,
    Delimiter,
    Encoding,
    Header,
    LayoutProfile,
    Series,
    Units,
    WorkbookContainer,
    canonical_json,
    parse_profile,
    profile_digest,
    require_splittable,
    select_series,
)
from app.core.layout_profile.matching import Known, match, unreviewed_quality
from app.core.layout_profile.named_columns import schema_header
from app.core.layout_profile.numbers import NONDETECTS, header_parts
from app.core.layout_profile.proposal import Proposal, QuestionKind, answer
from app.core.layout_profile.proposer import propose, propose_sheet
from app.core.layout_profile.quality_proposal import quality_signal
from app.core.layout_profile.record_batch import RecordBatch
from app.core.layout_profile.refusal import (
    CHANNEL_RULE_SETPOINT_MISMATCH,
    LAYOUT_BOUND_EXCEEDED,
    LAYOUT_CONTAINER_MISMATCH,
    LAYOUT_HEADER_ROW_OUT_OF_RANGE,
    LAYOUT_IDENTIFIER_CHANGED,
    LAYOUT_PROFILE_INVALID,
    LAYOUT_SAMPLE_CODE_MISSING,
    LAYOUT_SHEET_NOT_FOUND,
    LAYOUT_UNIT_CONFLICT,
    LAYOUT_WORKBOOK_FORMAT_UNSUPPORTED,
    LAYOUT_WORKBOOK_PROFILE_REQUIRED,
    LayoutRefusal,
    bound_refusal,
    cell_refusal,
    echo,
    listed_rows,
)
from app.core.layout_profile.review_sample import needs_layout_review, possible_sample_clock
from app.core.layout_profile.sample_groups import row_questions, unique_assay_rows
from app.core.layout_profile.samples import SAMPLE_CODE_CHARS, preview_samples, read_samples
from app.core.layout_profile.series_listing import list_series
from app.core.layout_profile.sniff import Sheet, read_sheet
from app.core.layout_profile.units import elapsed_unit_name
from app.core.layout_profile.unread_rows import Omissions
from app.core.layout_profile.workbook_headers import HeaderRows
from app.core.layout_profile.workbook_proposer import propose_workbook
from app.core.layout_profile.workbook_survey import (
    SheetSurvey,
    Survey,
    Unlikely,
    survey_workbook,
)
from app.core.layout_profile.xlsx_parts import SheetKind
from app.core.layout_profile.xlsx_sheet import column_letters

__all__ = [
    "Adaptation",
    "Blocks",
    "CHANNEL_RULE_SETPOINT_MISMATCH",
    "CellRejected",
    "Column",
    "Container",
    "DELIMITED_EXTENSIONS",
    "DelimitedContainer",
    "Delimiter",
    "Elapsed",
    "ElapsedHms",
    "ElapsedUnit",
    "Encoding",
    "EventColumns",
    "EventRow",
    "Header",
    "HeaderRows",
    "IdentifierColumn",
    "Known",
    "LAYOUT_BOUND_EXCEEDED",
    "LAYOUT_CONTAINER_MISMATCH",
    "LAYOUT_HEADER_ROW_OUT_OF_RANGE",
    "LAYOUT_IDENTIFIER_CHANGED",
    "LAYOUT_PROFILE_INVALID",
    "LAYOUT_SAMPLE_CODE_MISSING",
    "LAYOUT_SHEET_NOT_FOUND",
    "LAYOUT_UNIT_CONFLICT",
    "LAYOUT_WORKBOOK_FORMAT_UNSUPPORTED",
    "LAYOUT_WORKBOOK_PROFILE_REQUIRED",
    "LayoutProfile",
    "LayoutRefusal",
    "MAX_RECORDS",
    "MAX_SHEET_NAME_CHARS",
    "METRIC_CODE_CHARS",
    "NUL",
    "NONDETECTS",
    "NumberFormat",
    "Omissions",
    "Proposal",
    "QuestionKind",
    "ReadBlock",
    "RecordingClock",
    "RecordBatch",
    "SAMPLE_CODE_CHARS",
    "Series",
    "SeriesKeyColumn",
    "Sheet",
    "SheetKind",
    "SheetSurvey",
    "Survey",
    "TagColumn",
    "TimeColumn",
    "TimeEncoding",
    "Timestamp",
    "UNIT_CHARS",
    "UnitColumn",
    "Units",
    "Unlikely",
    "UnreadColumn",
    "ValueColumn",
    "WORKBOOK_EXTENSIONS",
    "WorkbookContainer",
    "admit_name",
    "answer",
    "bound_refusal",
    "canonical_json",
    "cell_refusal",
    "column_letters",
    "decode",
    "draft_signature",
    "echo",
    "elapsed_unit_name",
    "event_table",
    "execute",
    "fingerprint_layout",
    "header_parts",
    "kept_rules",
    "list_series",
    "listed_rows",
    "match",
    "nul_refusal",
    "outside_window",
    "parse_profile",
    "possible_sample_clock",
    "preview_samples",
    "profile_digest",
    "propose",
    "propose_sheet",
    "needs_layout_review",
    "unreviewed_quality",
    "quality_signal",
    "propose_workbook",
    "read_file",
    "read_result",
    "read_samples",
    "read_sheet",
    "read_value",
    "require_splittable",
    "schema_header",
    "select_series",
    "signature",
    "split_lines",
    "survey_workbook",
    "trailing_unit",
    "row_questions",
    "unique_assay_rows",
]
