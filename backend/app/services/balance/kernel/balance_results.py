"""Results of a reactor balance over a shared window."""

from dataclasses import dataclass

from app.schemas.run_opening_amounts import OpeningAmountEvidence
from app.services.balance.kernel.record import RateDeliveryEvidence, VolumeSource, WithdrawalSource


@dataclass(frozen=True, slots=True)
class SampleShareWarning:
    """One analytical draw that exceeds the working-volume share limit."""

    time_hours: float
    share: float


@dataclass(frozen=True, slots=True)
class RebuiltVolumeCorrection:
    """Cumulative gas and evaporation masses and the broth density at a volume reading."""

    carbon_dioxide_out_g: float
    oxygen_in_g: float
    evaporation_g: float
    density_g_per_l: float


@dataclass(frozen=True, slots=True)
class SpeciesBalance:
    """One species' terms in grams over the interval its call shares.

    Net formation is end minus start amount, minus delivered, plus withdrawn, plus removed.
    An unassayed species starts with its charges and deliveries included in the opening
    state. Its end amount, withdrawn amount and net formation are unknown.
    """

    species: str
    start_hours: float
    end_hours: float
    start_amount_g: float
    end_amount_g: float | None
    delivered_g: float
    withdrawn_g: float | None
    removed_g: float
    net_formation_g: float | None
    withdrawal_source: WithdrawalSource
    volume_source: VolumeSource
    sample_share_warnings: tuple[SampleShareWarning, ...] = ()
    opening_amount: OpeningAmountEvidence | None = None
    volume_correction: RebuiltVolumeCorrection | None = None
    volume_warning: str | None = None
    rate_delivery_evidence: tuple[RateDeliveryEvidence, ...] = ()


@dataclass(frozen=True, slots=True)
class SpeciesYield:
    """Net formation of one species per gram of another consumed, on one shared interval."""

    value_g_per_g: float
    formed: SpeciesBalance
    consumed: SpeciesBalance
