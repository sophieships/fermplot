"""Analysis choices for import and reading quality conventions."""

from collections.abc import Mapping
from typing import Literal

from app.core.analysis_choice_types import ChoiceEntry, ChoiceLevel

ConventionChoiceKey = Literal[
    "balance_repeat_advisory",
    "default_timezone",
    "quality_flag_severity",
    "raw_reading_immutable",
    "reading_quality_rules",
]

_FIXED: frozenset[ChoiceLevel] = frozenset()
_ORGANIZATION: frozenset[ChoiceLevel] = frozenset({"organisation"})

CONVENTION_CHOICES: Mapping[ConventionChoiceKey, ChoiceEntry] = {
    "balance_repeat_advisory": ChoiceEntry(
        "declaration",
        "Assay repeat advisory threshold",
        _ORGANIZATION,
        frozenset({"response_results"}),
        schema_paths=("AnalysisConventionsV1.repeat_relative_difference",),
    ),
    "default_timezone": ChoiceEntry.default(
        "Default import time zone",
        _ORGANIZATION,
        frozenset({"response_results", "summary", "board_figure", "display"}),
        "import_timezone_utc",
        1,
        "The upload form starts in UTC when the organization has no import time zone setting.",
        "tests/test_settings_api.py::test_missing_default_timezone_uses_utc",
        facts=("import_timezone_setting",),
    ),
    "quality_flag_severity": ChoiceEntry.default(
        "Automatic quality flag severity",
        _ORGANIZATION,
        frozenset({"response_results", "summary", "display"}),
        "quality_flag_warn",
        1,
        "Severity defaults to warning. Warnings and errors mark readings suspect.",
        "tests/test_quality_rules.py::test_range_rule_flags_below_range_values",
        facts=("quality_rule_configuration",),
    ),
    "raw_reading_immutable": ChoiceEntry(
        "guarantee",
        "Raw readings stay unchanged",
        _FIXED,
        frozenset({"response_results", "display"}),
        enforced_by=(
            "tests/test_curation_reprocess.py::test_reprocess_replays_then_reverses_current_rows",
        ),
    ),
    "reading_quality_rules": ChoiceEntry.default(
        "Reading quality rules",
        _ORGANIZATION,
        frozenset({"response_results", "summary", "display"}),
        "quality_default_range_rule",
        1,
        "A metric without configured quality rules uses the range check.",
        "tests/test_quality_rules.py::test_range_rule_flags_below_range_values",
        facts=("quality_rule_configuration",),
    ),
}
