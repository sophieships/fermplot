"""The declared buffers and the advisory note for readings outside their span."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, WithJsonSchema, field_validator

from app.schemas.choice_coverage import NotAChoice, choice_bearing
from app.schemas.common import Closed, DecimalRead

BufferPH = Annotated[
    Decimal,
    Field(allow_inf_nan=False, max_digits=24, decimal_places=12),
    WithJsonSchema(
        {
            "description": (
                "A finite decimal number or decimal string. Exponent notation is accepted. "
                "At most 12 whole-number digits and 12 decimal places are allowed. Leading "
                "whole-number zeros and trailing fractional zeros do not count."
            ),
            "anyOf": [
                {"type": "number"},
                {
                    "type": "string",
                    "pattern": (
                        r"^(?!^[-+.]*$)[+-]?0*(?:\d{0,12}|"
                        r"(?=[\d.]{1,25}0*$)\d{0,12}\.\d{0,12}0*$)"
                    ),
                },
            ],
        },
        mode="validation",
    ),
]


@choice_bearing()
class PHCalibrationDeclare(Closed):
    """Buffer pH values used to calibrate the run's inline pH probe."""

    buffers: Annotated[
        list[BufferPH], Field(min_length=2), NotAChoice("Records the buffers used on the run.")
    ]

    @field_validator("buffers")
    @classmethod
    def _bracket(cls, buffers: list[Decimal]) -> list[Decimal]:
        if min(buffers) == max(buffers):
            raise ValueError("Provide buffers at two or more distinct pH values.")
        return sorted(buffers)


@choice_bearing()
class PHCalibrationRead(Closed):
    """The run's declared buffers, or null before a declaration."""

    buffers: Annotated[
        list[DecimalRead] | None, NotAChoice("Reports the buffers declared for the run.")
    ]


@choice_bearing()
class OutsideCalibratedSpanNote(Closed):
    """Advisory evidence that an inline pH reading lies outside the declared buffer span."""

    code: Literal["outside_calibrated_span"] = "outside_calibrated_span"
    lower_ph: Annotated[DecimalRead, NotAChoice("Reports the lowest declared buffer pH.")]
    upper_ph: Annotated[DecimalRead, NotAChoice("Reports the highest declared buffer pH.")]


ReadingNotes = dict[int, list[OutsideCalibratedSpanNote]]
