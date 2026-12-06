"""Analysis choices for reactor balances and run withdrawals."""

from collections.abc import Mapping
from typing import Literal

from app.core.analysis_choice_types import ChoiceEntry, ChoiceLevel, DefaultRule
from app.core.withdrawal_kinds import (
    SAMPLE_SHARE_WARNING,
    SAMPLE_SHARE_WARNING_RULE,
    SAMPLE_SHARE_WARNING_VERSION,
    WITHDRAWAL_KIND_RULE,
    WITHDRAWAL_KIND_VERSION,
)

BalanceChoiceKey = Literal[
    "sample_share_warning",
    "withdrawal_kind",
]

_FIXED: frozenset[ChoiceLevel] = frozenset()
_RUN: frozenset[ChoiceLevel] = frozenset({"run"})

BALANCE_CHOICES: Mapping[BalanceChoiceKey, ChoiceEntry] = {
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
