"""Feed rate quantity kinds, canonical units and allowed bases."""

from typing import Literal, NamedTuple

RateBasis = Literal["vessel", "current_volume", "initial_volume"]
FeedRateKind = Literal[
    "vessel_volume_feed_rate",
    "broth_volume_feed_rate",
    "vessel_mass_feed_rate",
    "broth_mass_feed_rate",
]


class FeedRate(NamedTuple):
    """The unit and dimensional basis of a feed rate."""

    unit: str
    weighed: bool
    per_broth_volume: bool


FEED_RATES: dict[str, FeedRate] = {
    "vessel_volume_feed_rate": FeedRate("L/h", False, False),
    "broth_volume_feed_rate": FeedRate("L/(h·L)", False, True),
    "vessel_mass_feed_rate": FeedRate("g/h", True, False),
    "broth_mass_feed_rate": FeedRate("g/L/h", True, True),
}
MASS_CHANNELS = frozenset({"cumulative_mass_delivered", "bottle_mass"}) | {
    kind for kind, rate in FEED_RATES.items() if rate.weighed
}
VOLUME_CHANNELS = frozenset({"cumulative_volume_delivered"}) | {
    kind for kind, rate in FEED_RATES.items() if not rate.weighed
}


def rate_basis_problem(kind: str | None, basis: RateBasis | None) -> str | None:
    """Explain why a channel's declared rate basis cannot be used."""
    rate = FEED_RATES.get(kind) if kind is not None else None
    if rate is None:
        return "Only a rate channel can declare a rate basis." if basis is not None else None
    if basis is None:
        return "A rate channel needs a stated rate basis."
    if rate.per_broth_volume and basis == "vessel":
        return "A rate per liter needs a current or initial volume basis."
    if not rate.per_broth_volume and basis != "vessel":
        return "A rate for the whole vessel needs the vessel basis."
    return None
