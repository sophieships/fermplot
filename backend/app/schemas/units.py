"""Schemas for unit management endpoints."""

from datetime import datetime
from typing import Optional, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class UnitResponse(BaseModel):
    """Serialized unit record with conversion metadata."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    symbol: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)
    unit_type: str = Field(..., min_length=1)
    conversion_factor: Optional[float] = None
    conversion_offset: Optional[float] = None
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
    """Editable conversion fields for a unit."""

    conversion_factor: Optional[float] = None
    conversion_offset: Optional[float] = None
    base_unit_id: Optional[UUID] = None

    @model_validator(mode="after")
    def validate_payload(self) -> Self:
        """Reject empty updates, invalid factors, and inconsistent state."""
        if not self.model_fields_set:
            raise ValueError("At least one conversion field must be provided")
        if self.conversion_factor == 0:
            raise ValueError("conversion_factor must be non-zero")
        if (
            "conversion_factor" in self.model_fields_set
            and self.conversion_factor is None
            and "base_unit_id" not in self.model_fields_set
        ):
            # Clearing factor without also clearing base_unit_id creates invalid state
            raise ValueError(
                "Cannot clear conversion_factor while base_unit_id is set; "
                "clear base_unit_id first or set both"
            )
        return self
