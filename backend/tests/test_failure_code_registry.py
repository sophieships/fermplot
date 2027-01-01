"""Every failure code ingestion can raise has a retry policy and a safe cause, and no other does."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from app.core.attempt_policies import FAILURE_POLICIES, UNCLASSIFIED_FAILURE_CODE
from app.services.ingestion_failure_messages import (
    GENERIC_FAILURE_MESSAGE,
    safe_failure_message,
)
from app.services.upload_destination import UploadDestinationError

pytestmark = pytest.mark.core

_APP = Path(__file__).resolve().parents[1] / "app"

# Every module that can put a code on `IngestionJob.error_detail`.
_CODE_SOURCES = (
    "core/ambr/catalog.py",
    "core/ambr/history.py",
    "core/ambr/options.py",
    "core/ambr/package.py",
    "core/ambr/producer.py",
    "core/ambr/refusal.py",
    "core/csv_processor.py",
    "core/duplicate_timestamps.py",
    "core/parse_refusal_codes.py",
    "core/attempt_policies.py",
    "core/assay_reader_options.py",
    "core/assay_rows.py",
    "core/cedex_bio_ht.py",
    "core/layout_profile/admission.py",
    "core/layout_profile/cells.py",
    "core/layout_profile/clock_review.py",
    "core/layout_profile/container.py",
    "core/layout_profile/executor.py",
    "core/layout_profile/joint_keys.py",
    "core/layout_profile/refusal.py",
    "core/layout_profile/samples.py",
    "core/layout_profile/sample_groups.py",
    "core/layout_profile/unread_rows.py",
    "core/layout_profile/workbook.py",
    "core/layout_profile/workbook_cells.py",
    "core/layout_profile/xlsx_bounds.py",
    "core/layout_profile/xlsx_grid.py",
    "core/layout_profile/xlsx_parts.py",
    "core/layout_profile/xlsx_sheet.py",
    "core/nucleoview.py",
    "core/profiled_samples.py",
    "core/profiled_table.py",
    "core/report_lines.py",
    "core/source_file.py",
    "core/strict_timestamp.py",
    "core/vi_cell_xr.py",
    "core/withdrawal_kinds.py",
    "services/acquisitions.py",
    "services/assay_csv.py",
    "services/assay_csv_header.py",
    "services/assay_samples.py",
    "services/channel_rules.py",
    "services/curation/remap_handler.py",
    "services/curation_errors.py",
    "services/empty_ingestion.py",
    "services/ingestion_pipeline.py",
    "services/run_origin_sample_hours.py",
    "services/run_time_frame_publication.py",
    "services/unit_resolution.py",
    "workers/ingestion.py",
    "workers/ingestion_payload.py",
)

# Read back off a normalized row's `norm_metadata`, never off a job: a row left
# uncurated is a notice about that row, not a failed attempt.
_ROW_NOTICE_CODES = frozenset({"unit_incompatible", "unit_value_not_finite"})

_CODE_FIELDS = frozenset({"code", "error_code"})


def _string_constants(trees: dict[str, ast.Module]) -> dict[str, str]:
    """Map every module-level name bound to a plain string to that string."""
    constants: dict[str, str] = {}
    for tree in trees.values():
        for node in tree.body:
            if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Constant):
                continue
            if not isinstance(node.value.value, str):
                continue
            for target in node.targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = node.value.value
    return constants


def _code_parameter_positions(trees: dict[str, ast.Module]) -> dict[str, int]:
    """Map each callable that takes a `code` parameter to that parameter's index in a call.

    A class maps through its `__init__`. A method maps as `.name`, the way a call spells it.
    """
    positions: dict[str, int] = {}
    for tree in trees.values():
        methods: set[ast.FunctionDef] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for statement in node.body:
                    if not isinstance(statement, ast.FunctionDef):
                        continue
                    methods.add(statement)
                    names = [argument.arg for argument in statement.args.args[1:]]
                    if "code" in names:
                        callee = node.name if statement.name == "__init__" else f".{statement.name}"
                        positions[callee] = names.index("code")
            elif isinstance(node, ast.FunctionDef) and node not in methods:
                names = [argument.arg for argument in node.args.args]
                if "code" in names:
                    positions[node.name] = names.index("code")
    return positions


def _local_assignments(tree: ast.Module) -> dict[str, list[ast.expr]]:
    """Map every name a function in the module binds by assignment to the values bound."""
    assigned: dict[str, list[ast.expr]] = {}
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue
        for node in ast.walk(function):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        assigned.setdefault(target.id, []).append(node.value)
    return assigned


def _declared_codes(
    sources: tuple[str, ...] = _CODE_SOURCES, **http_positions: int
) -> dict[str, set[str]]:
    """Collect every stable failure code the ingestion modules can produce."""
    trees = {path: ast.parse((_APP / path).read_text()) for path in sources}
    constants = _string_constants(trees)
    positions = _code_parameter_positions(trees)
    positions.update(http_positions)

    def resolve(
        node: ast.expr | None,
        local: dict[str, list[ast.expr]],
        seen: frozenset[str] = frozenset(),
    ) -> set[str]:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, ast.IfExp):
            return resolve(node.body, local, seen) | resolve(node.orelse, local, seen)
        if isinstance(node, ast.Name):
            if node.id in constants:
                return {constants[node.id]}
            if node.id in seen:
                return set()
            return {
                code
                for value in local.get(node.id, ())
                for code in resolve(value, local, seen | {node.id})
            }
        return set()

    # The destination service also declares HTTP-only admission refusals.
    codes: dict[str, set[str]] = {
        UploadDestinationError.code: {"services/upload_destination.py:UploadDestinationError"}
    }

    def record(values: set[str], origin: str) -> None:
        for value in values:
            codes.setdefault(value, set()).add(origin)

    for path, tree in trees.items():
        # Route modules reuse names such as INVALID_REQUEST for different codes.
        if http_positions:
            constants.update(_string_constants({path: tree}))
        local = _local_assignments(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for statement in node.body:
                    if isinstance(statement, ast.Assign) and any(
                        isinstance(target, ast.Name) and target.id == "code"
                        for target in statement.targets
                    ):
                        record(resolve(statement.value, local), f"{path}:{node.name}")
            elif isinstance(node, ast.Return) and path.startswith("api/source_file_"):
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    record({node.value.value}, path)
            elif isinstance(node, ast.Call):
                for keyword in node.keywords:
                    if keyword.arg in _CODE_FIELDS:
                        record(resolve(keyword.value, local), path)
                callee = (
                    node.func.id
                    if isinstance(node.func, ast.Name)
                    else f".{node.func.attr}"
                    if isinstance(node.func, ast.Attribute)
                    else None
                )
                index = positions.get(callee or "")
                if index is not None and len(node.args) > index:
                    record(resolve(node.args[index], local), path)
            elif isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values, strict=True):
                    if isinstance(key, ast.Constant) and key.value in _CODE_FIELDS:
                        record(resolve(value, local), path)
            elif isinstance(node, ast.FunctionDef):
                arguments = node.args
                positional = arguments.posonlyargs + arguments.args
                offset = len(positional) - len(arguments.defaults)
                defaulted = list(zip(positional[offset:], arguments.defaults, strict=True))
                defaulted += [
                    (argument, default)
                    for argument, default in zip(
                        arguments.kwonlyargs, arguments.kw_defaults, strict=True
                    )
                    if default is not None
                ]
                for argument, default in defaulted:
                    if argument.arg in _CODE_FIELDS:
                        record(resolve(default, local), path)

    for code in _ROW_NOTICE_CODES:
        codes.pop(code, None)
    return codes


def test_every_code_ingestion_can_raise_has_a_policy():
    missing = {
        code: sorted(origins)
        for code, origins in _declared_codes().items()
        if code not in FAILURE_POLICIES
    }
    assert missing == {}, (
        "these ingestion failure codes have no retry policy; add them to "
        f"app/core/attempt_policies.py: {missing}"
    )


def test_the_scan_finds_the_codes_the_pipeline_is_known_to_raise():
    # Without this, a scanner that silently stopped matching would make the
    # coverage test above pass by finding nothing.
    declared = _declared_codes()
    assert {
        "assay_csv_invalid",
        "assay_duplicate_result",
        "assay_sample_metadata_conflict",
        "assay_unit_incompatible",
        "attempt_lease_expired",
        "curation_failed",
        "duplicate_timestamp",
        "invalid_worker_payload",
        "layout_tag_missing",
        "layout_unit_changed",
        "no_columns_matched_metric_catalog",
        "no_rows_parsed",
        "non_finite_value",
        "remap_metric_reprocess_failed",
        "source_file_missing",
        "source_interpretation_unsupported",
        "timestamp_format_invalid",
        "unknown_analyte",
        "unknown_unit",
    } <= set(declared)


def test_the_registry_declares_no_code_ingestion_cannot_raise():
    # The unclassified code has no raise site by definition: it is what an
    # unnamed failure falls back to.
    assert set(FAILURE_POLICIES) - {UNCLASSIFIED_FAILURE_CODE} == set(_declared_codes())


def test_every_failure_code_has_a_safe_user_facing_cause():
    generic = sorted(
        code
        for code in FAILURE_POLICIES
        if code != UNCLASSIFIED_FAILURE_CODE
        and safe_failure_message(code, {}) == GENERIC_FAILURE_MESSAGE
    )
    assert generic == [], (
        "these codes fall back to the generic cause; add a sentence to "
        f"app/services/ingestion_failure_messages.py: {generic}"
    )


def test_an_origin_refusal_names_ten_samples_and_counts_the_rest():
    conflicts = [
        {
            "kind": "sample",
            "id": f"id-{number}",
            "sample_code": f"S{number}",
            "supplied_hours": 5.0,
            "derived_hours": 3.0,
        }
        for number in range(1, 13)
    ]
    message = safe_failure_message(
        "run_origin_hours_disagree",
        {"origin_ts_utc": "2025-01-01T08:00:00+00:00", "conflicts": conflicts},
    )

    assert "Sample 'S10' (id-10): 5.0 h supplied, 3.0 h from its timestamp." in message
    assert "S11" not in message
    assert "2 more samples disagree." in message


def test_import_refusals_have_a_reason_and_a_next_step():
    from app.core.layout_profile import refusal
    from app.main import app

    sources = tuple(
        str(path.relative_to(_APP))
        for folder in ("api", "api/endpoints", "services")
        for pattern in (
            "upload*.py",
            "ingestion.py",
            "source_file*.py",
            "source_profile*.py",
            "staged_source_files.py",
        )
        for path in (_APP / folder).glob(pattern)
    )
    codes = set(FAILURE_POLICIES) | set(
        _declared_codes(sources, Refusal=1, BatchRefusal=0, coded_refusal=0)
    )
    codes.update(
        value for name, value in vars(refusal).items() if name.isupper() and isinstance(value, str)
    )

    schema = app.openapi()
    seen = set()

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            ref = value.get("$ref")
            if ref and ref not in seen:
                seen.add(ref)
                visit(schema["components"]["schemas"][ref.rsplit("/", 1)[1]])
            code = value.get("properties", {}).get("code", {})
            if "const" in code:
                codes.add(code["const"])
            codes.update(code.get("enum", ()))
            for item in value.values():
                visit(item)

    for path, operations in schema["paths"].items():
        if path.startswith(("/api/upload", "/api/source-", "/api/ingestions")):
            visit(operations)
    lib = _APP.parents[1] / "frontend/src/lib"
    catalog = json.loads((lib / "import-messages.json").read_text())
    catalog.update(json.loads((lib / "instrument-messages.json").read_text()))
    assert sorted(codes - catalog.keys()) == []
    for code, message in catalog.items():
        reason, action = message.split("\n")
        assert reason.strip() and action.strip(), code
        assert not re.search(
            r"\b(?:enter|type(?: in)?|substitute|fill in|replace with) "
            r"(?!the recorded |the sample code from )"
            r"|\b(?:use|try|put) (?:a ratio such as )?[-+]?\d",
            action,
            re.IGNORECASE,
        ), f"{code}: never suggest an unrecorded value"
