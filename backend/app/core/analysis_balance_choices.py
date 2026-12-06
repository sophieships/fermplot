"""Analysis choices for reactor balances and run withdrawals."""

from collections.abc import Mapping
from typing import Literal

from app.core.analysis_choice_types import ChoiceEntry, ChoiceLevel, DefaultRule
from app.core.sample_order import SAMPLE_ORDER_DEFAULT_RULE, SAMPLE_ORDER_DEFAULT_VERSION
from app.core.withdrawal_kinds import (
    SAMPLE_SHARE_WARNING,
    SAMPLE_SHARE_WARNING_RULE,
    SAMPLE_SHARE_WARNING_VERSION,
    WITHDRAWAL_KIND_RULE,
    WITHDRAWAL_KIND_VERSION,
)

BalanceChoiceKey = Literal[
    "addition_kind",
    "sample_order",
    "sample_share_warning",
    "withdrawal_kind",
]

_FIXED: frozenset[ChoiceLevel] = frozenset()
_RUN: frozenset[ChoiceLevel] = frozenset({"run"})

BALANCE_CHOICES: Mapping[BalanceChoiceKey, ChoiceEntry] = {
    "addition_kind": ChoiceEntry(
        "declaration",
        "Solution addition kind",
        _RUN,
        frozenset({"response_results"}),
        schema_paths=("AdditionDeclare.kind",),
    ),
    "sample_order": ChoiceEntry.default(
        "Sample order",
        _RUN,
        frozenset({"response_results", "display"}),
        SAMPLE_ORDER_DEFAULT_RULE,
        SAMPLE_ORDER_DEFAULT_VERSION,
        "A volume reading precedes any sample at its time unless the source declares otherwise.",
        "tests/test_run_balance_order.py::test_balance_reads_sample_order_from_the_volume_profile",
        schema_paths=("SourceProfileProposal.sample_order", "SourceProfileCreate.sample_order"),
    ),
    "sample_share_warning": ChoiceEntry.default(
        "Analytical sample share warning",
        _FIXED,
        frozenset({"display"}),
        SAMPLE_SHARE_WARNING_RULE,
        SAMPLE_SHARE_WARNING_VERSION,
        f"Warn when one analytical sample exceeds {SAMPLE_SHARE_WARNING:.0%} of working volume.",
        "tests/test_withdrawal_kinds.py::test_balance_withdrawals_and_sample_share",
    ),
    "withdrawal_kind": ChoiceEntry(
        "declaration",
        "Withdrawal kind",
        _RUN,
        frozenset({"response_results", "display"}),
        rule=DefaultRule(
            WITHDRAWAL_KIND_RULE,
            WITHDRAWAL_KIND_VERSION,
            "An unstated withdrawal kind is an analytical sample.",
            (),
            "tests/test_withdrawal_kinds.py::test_withdrawal_kinds_and_correction",
        ),
    ),
}
