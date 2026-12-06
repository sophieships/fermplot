"""Document and read schemas for analysis conventions."""

from datetime import datetime
from decimal import Decimal

from pydantic import Field

from app.schemas.common import ClosedStrict, ResponseModel


class AnalysisConventionsV1(ClosedStrict):
    """Analysis conventions with the confidence level and power fermPlot supports."""

    schema_version: int = Field(ge=1, le=1)
    confidence_level: float = Field(ge=0.95, le=0.95)
    power: float = Field(ge=0.80, le=0.80)

    @property
    def test_level(self) -> float:
        """Return the decimal complement of the recorded confidence level."""
        return float(1 - Decimal(str(self.confidence_level)))


class AnalysisConventionVersionRead(ResponseModel):
    """Public fields of an analysis convention version."""

    version: int
    document: AnalysisConventionsV1
    reason: str
    created_at: datetime
