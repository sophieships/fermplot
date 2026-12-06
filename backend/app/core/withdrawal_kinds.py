"""Withdrawal codes and the default applied when the source states no kind."""

from enum import StrEnum


class WithdrawalKind(StrEnum):
    """The purpose of a broth withdrawal."""

    ANALYTICAL_SAMPLE = "analytical_sample"
    PARTIAL_HARVEST = "partial_harvest"
    FINAL_HARVEST = "final_harvest"


HARVEST_KINDS = frozenset({WithdrawalKind.PARTIAL_HARVEST, WithdrawalKind.FINAL_HARVEST})
WITHDRAWAL_KIND_RULE = "withdrawal_kind_default"
WITHDRAWAL_KIND_VERSION = 1
WITHDRAWAL_KIND_DEFAULT = WithdrawalKind.ANALYTICAL_SAMPLE
WITHDRAWAL_KIND_ORIGIN = {
    "kind": "default_rule",
    "rule_id": WITHDRAWAL_KIND_RULE,
    "version": WITHDRAWAL_KIND_VERSION,
}
SAMPLE_SHARE_WARNING_RULE = "sample_share_warning"
SAMPLE_SHARE_WARNING_VERSION = 1
SAMPLE_SHARE_WARNING = 0.05

_KINDS_BY_CODE = {kind.value: kind for kind in WithdrawalKind}

UNKNOWN_WITHDRAWAL_KIND = "unknown_withdrawal_kind"
WITHDRAWAL_KIND_REASON = "does not name a recognized withdrawal kind"


def withdrawal_kind_from_label(
    label: str, labels: dict[str, WithdrawalKind] | None = None
) -> WithdrawalKind | None:
    """Read a stripped, case-folded label using the profile's mapping and standard codes."""
    key = label.strip().casefold()
    if labels is not None and key in labels:
        return labels[key]
    return _KINDS_BY_CODE.get(key.replace(" ", "_"))
