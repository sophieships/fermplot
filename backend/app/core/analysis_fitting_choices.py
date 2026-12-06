"""Analysis choices for interpreting readings against declared calibrations."""

from collections.abc import Mapping
from typing import Literal

from app.core.analysis_choice_types import ChoiceEntry

FittingChoiceKey = Literal["ph_outside_calibrated_span"]

FITTING_CHOICES: Mapping[FittingChoiceKey, ChoiceEntry] = {
    "ph_outside_calibrated_span": ChoiceEntry.default(
        "pH readings outside the calibration span",
        frozenset(),
        frozenset({"display"}),
        "ph_outside_calibrated_span",
        1,
        "Electrode error can grow beyond the lowest and highest calibration buffers.",
        "tests/test_ph_calibration.py::test_run_calibration_marks_only_outside_ph_readings",
        facts=("ph_calibration_buffers", "ph_readings"),
        schema_paths=("OutsideCalibratedSpanNote.code",),
    ),
}
