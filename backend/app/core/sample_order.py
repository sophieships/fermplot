"""The order of time-coincident readings and vessel events."""

from enum import StrEnum

SAMPLE_ORDER_DEFAULT_RULE = "sample_order_default"
SAMPLE_ORDER_DEFAULT_VERSION = 1


class SampleOrder(StrEnum):
    """Whether readings precede or follow samples at the same time."""

    BEFORE = "reading_before_sample"
    AFTER = "reading_after_sample"


DEFAULT_SAMPLE_ORDER = SampleOrder.BEFORE
