"""Kinetic helpers for deterministic bioprocess simulation."""

from __future__ import annotations


def monod(substrate_g_per_l: float, mu_max: float, ks_g_per_l: float) -> float:
    """Return Monod specific growth rate."""
    substrate = max(substrate_g_per_l, 0.0)
    return mu_max * substrate / (ks_g_per_l + substrate)


def feed_rate_l_per_h(time_h: float, feed_start_h: float) -> float:
    """Return a smooth fed-batch feed profile."""
    if time_h < feed_start_h:
        return 0.0
    return min(0.012, 0.0025 + 0.00035 * (time_h - feed_start_h))


def gas_outlet_fractions(
    *,
    our_mmol_per_l_h: float,
    cer_mmol_per_l_h: float,
    air_l_per_min: float,
    volume_l: float,
) -> tuple[float, float]:
    """Solve outlet O2 and CO2 fractions from biological OUR/CER."""
    molar_flow_per_l_h = (air_l_per_min / volume_l) * 60.0 / 22.4
    delta_o2 = our_mmol_per_l_h / 1000.0 / molar_flow_per_l_h
    delta_co2 = cer_mmol_per_l_h / 1000.0 / molar_flow_per_l_h
    return max(0.0, 0.2095 - delta_o2), 0.0004 + delta_co2
