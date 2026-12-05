"""Responses for the organism dry weight reference."""

from pydantic import BaseModel, ConfigDict


class DryWeightFactorRead(BaseModel):
    """A published factor, its measurement context, and its citation."""

    model_config = ConfigDict(frozen=True)

    factor_min_g_per_l_per_od: float
    factor_max_g_per_l_per_od: float
    strain: str | None
    wavelength_nm: int | None
    instrument: str | None
    path_length: str | None
    growth_conditions: str | None
    authors: str
    year: int
    title: str
    journal: str | None
    doi: str | None
    url: str | None
    locator: str


class DryWeightFactorRange(BaseModel):
    """The span and row count of published factors at 600 nm."""

    factor_min_g_per_l_per_od: float
    factor_max_g_per_l_per_od: float
    count: int


class DryWeightFactorsResponse(BaseModel):
    """An organism's published factors at all wavelengths."""

    organism_code: str
    range_600_nm: DryWeightFactorRange | None
    rows: list[DryWeightFactorRead]
