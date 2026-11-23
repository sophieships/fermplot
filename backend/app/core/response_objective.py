"""The objective vocabulary of a study response."""

from enum import StrEnum


class ResponseObjective(StrEnum):
    """Presentation and eligibility context of a response; never a numerical method."""

    DESCRIPTIVE = "descriptive"
    MAXIMIZE = "maximize"
    MINIMIZE = "minimize"
    TARGET = "target"
    WITHIN_RANGE = "within_range"
