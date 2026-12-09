"""Closed vessel equipment vocabularies."""

from typing import Literal

ImpellerType = Literal["rushton_turbine", "pitched_blade", "marine_propeller", "other"]
PowerNumberOrigin = Literal["vendor_sheet", "measured", "literature"]
