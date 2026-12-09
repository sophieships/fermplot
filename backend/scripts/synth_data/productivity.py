"""Product assay and opening evidence shared by the generator and scoring harness."""

from collections.abc import Iterable
from dataclasses import dataclass

from app.core.opening_amount_rules import OPENING_ASSAY_MAX_HOURS
from scripts.synth_data.observations import PRODUCT


@dataclass(frozen=True, slots=True)
class ProductAssay:
    """An exported concentration, its clean ledger pool and its opening rationale."""

    column: str
    pool: str
    species: str
    zero_reason: str


_ECOLI = ProductAssay(PRODUCT, "product", "product", "Not expressed before induction.")
PRODUCT_ASSAYS = {
    "ecoli_glucose": _ECOLI,
    "ecoli_glucose_baseline": _ECOLI,
    "ecoli_recombinant": _ECOLI,
    "cho_fed_batch": ProductAssay(
        PRODUCT, "product", "product", "The inoculum and fresh medium contain no product."
    ),
    "pichia_methanol": ProductAssay(
        PRODUCT, "product", "product", "Not expressed before methanol induction."
    ),
    "bacillus_secreted": ProductAssay(
        PRODUCT, "product", "product", "The inoculum and fresh medium contain no product."
    ),
    "penicillium_penicillin": ProductAssay(
        "Penicillin (g/L)",
        "product",
        "penicillin",
        "The inoculum and fresh medium contain no penicillin.",
    ),
    "yeast_ethanol": ProductAssay(
        "Ethanol (g/L)", "ethanol", "ethanol", "The inoculum and fresh medium contain no ethanol."
    ),
}


def opening_assay_time(times: Iterable[float], start: float, end: float) -> float | None:
    """Find the first product assay within the opening tolerance before harvest."""
    return min(
        (time for time in times if start <= time <= start + OPENING_ASSAY_MAX_HOURS and time < end),
        default=None,
    )
