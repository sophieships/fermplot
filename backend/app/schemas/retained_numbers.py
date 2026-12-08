"""Exact numeric encodings for retained scientific inputs."""

from __future__ import annotations

import math
from typing import Literal, Self

from pydantic import model_validator

from app.schemas.common import ClosedStrict


class RetainedNumber(ClosedStrict):
    """An exact binary64 value or an explicit absent/non-finite storage marker."""

    kind: Literal["finite", "null", "nan", "positive_infinity", "negative_infinity", "overflow"]
    hexadecimal: str | None = None

    @model_validator(mode="after")
    def _exact_number(self) -> Self:
        if self.kind == "finite":
            hexadecimal = self._finite_hexadecimal()
            value = float.fromhex(hexadecimal)
            if not math.isfinite(value) or value.hex() != hexadecimal:
                raise ValueError("retained finite numbers require canonical binary64 hexadecimal")
        elif self.hexadecimal is not None:
            raise ValueError("storage markers cannot carry a finite value")
        return self

    def _finite_hexadecimal(self) -> str:
        hexadecimal = self.hexadecimal
        if hexadecimal is None or len(hexadecimal) > 32:
            raise ValueError("finite retained numbers require bounded hexadecimal values")
        return hexadecimal

    @classmethod
    def encode(cls, value: float | None) -> RetainedNumber:
        """Preserve exact finite values, negative zero and missing/non-finite markers."""
        if value is None:
            return cls(kind="null")
        if isinstance(value, bool):
            raise ValueError("booleans are not scientific numbers")
        if math.isnan(value):
            return cls(kind="nan")
        if math.isinf(value):
            return cls(kind="positive_infinity" if value > 0 else "negative_infinity")
        return cls(kind="finite", hexadecimal=float(value).hex())

    def decode(self) -> float | None:
        """Reconstruct the exact retained binary64 value without decimal conversion."""
        if self.kind == "finite":
            return float.fromhex(self._finite_hexadecimal())
        return {
            "null": None,
            "nan": math.nan,
            "positive_infinity": math.inf,
            "negative_infinity": -math.inf,
            "overflow": math.inf,
        }[self.kind]
