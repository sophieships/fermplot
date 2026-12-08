"""Schemas for unit management endpoints."""

from datetime import datetime
from fractions import Fraction
from typing import Optional, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

from app.core.exact_ratio import parse_ratio, ratio_to_columns
from app.schemas.common import JsonInteger, ResponseModel


class UnitResponse(ResponseModel):
    """Serialized unit record with conversion metadata.

    ``conversion_factor`` and ``conversion_offset`` are binary64 approximations;
    ``conversion_factor_exact`` and ``conversion_offset_exact`` carry the stored ratio
    as text (``"5/9"``, ``"-160/9"``).
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    symbol: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    unit_type: str = Field(..., min_length=1)
    conversion_factor: Optional[float] = None
    conversion_offset: Optional[float] = None
    conversion_factor_exact: Optional[str] = None
    conversion_offset_exact: Optional[str] = None
    base_unit_id: Optional[UUID] = None
    created_at: datetime
    updated_at: datetime


class UnitChainItem(BaseModel):
    """One step in a unit's base-unit ancestry."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    symbol: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    unit_type: str = Field(..., min_length=1)


class UnitDetailResponse(UnitResponse):
    """Detailed unit response including its base-unit chain."""

    base_unit_chain: list[UnitChainItem] = Field(default_factory=list)


class UnitUpdate(BaseModel):
    """Editable conversion fields for a unit.

    A factor or offset is a JSON string holding a ratio (``"5/9"``) or decimal text
    (``"0.001"``), a JSON integer read exactly, or a JSON floating-point number read as
    its shortest round-trip decimal. The parsed ratios are available as :attr:`factor_ratio`
    and :attr:`offset_ratio`.
    """

    conversion_factor: Optional[JsonInteger | float | str] = None
    conversion_offset: Optional[JsonInteger | float | str] = None
    base_unit_id: Optional[UUID] = None

    _factor_ratio: Optional[Fraction] = PrivateAttr(default=None)
    _offset_ratio: Optional[Fraction] = PrivateAttr(default=None)

    @field_validator("conversion_factor", "conversion_offset", mode="before")
    @classmethod
    def reject_booleans(cls, value: object) -> object:
        """Stop ``true`` from coercing to the factor 1 before the union is tried."""
        if isinstance(value, bool):
            raise ValueError("a ratio cannot be a boolean")
        return value

    @model_validator(mode="after")
    def validate_payload(self) -> Self:
        """Reject empty updates, invalid ratios, and inconsistent state."""
        if not self.model_fields_set:
            raise ValueError("At least one conversion field must be provided")
        if self.conversion_factor is not None:
            self._factor_ratio = self._parse("conversion_factor", self.conversion_factor)
        if self.conversion_offset is not None:
            self._offset_ratio = self._parse("conversion_offset", self.conversion_offset)
        if (
            "conversion_factor" in self.model_fields_set
            and self.conversion_factor is None
            and "base_unit_id" not in self.model_fields_set
        ):
            raise ValueError(
                "Cannot clear conversion_factor while base_unit_id is set; "
                "clear base_unit_id first or set both"
            )
        return self

    @staticmethod
    def _parse(field: str, value: int | float | str) -> Fraction:
        try:
            ratio = parse_ratio(value)
            ratio_to_columns(ratio)
        except ValueError as exc:
            raise ValueError(f"{field}: {exc}") from exc
        return ratio

    @property
    def factor_ratio(self) -> Optional[Fraction]:
        """The parsed factor, or None when absent or cleared."""
        return self._factor_ratio

    @property
    def offset_ratio(self) -> Optional[Fraction]:
        """The parsed offset, or None when absent or cleared."""
        return self._offset_ratio
