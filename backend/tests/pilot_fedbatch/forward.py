"""Unrounded inventories, exchange, and forward answers for the pilot fixture."""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from statistics import linear_regression

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "pilot_fedbatch"
CASE = tomllib.loads((FIXTURE / "case.toml").read_text())

SPECIES = ("glucose", "xylose", "biomass", "threonine", "acetate", "ammonia")


def to_minute(hour: float) -> int:
    return round(hour * 60)


def molar_mass(species: str) -> float:
    composition = CASE["composition"]
    atomic = composition["atomic_mass_g_per_mol"]
    return sum(atomic[element] * count for element, count in composition[species].items())


def _weights(species: str) -> tuple[float, float, float]:
    formula = CASE["composition"][species]
    c, h, o, n = (formula.get(element, 0) for element in "CHON")
    organic = 1 - CASE["composition"]["biomass_ash_mass_fraction"] if species == "biomass" else 1
    return tuple(
        count * organic / molar_mass(species) for count in (c, n, 4 * c + h - 2 * o - 3 * n)
    )


WEIGHTS = dict(zip(SPECIES, map(_weights, SPECIES), strict=True))
O2_G_PER_MOL = molar_mass("oxygen")
CO2_G_PER_MOL = molar_mass("carbon_dioxide")


def _element(weights_index: int, amounts: dict[str, float]) -> float:
    return sum(WEIGHTS[species][weights_index] * amount for species, amount in amounts.items())


@dataclass(frozen=True)
class Reading:
    mass_g: float
    density_g_per_l: float
    amounts: dict[str, float]
    net_formed: dict[str, float]
    feed_l: float
    base_g: float
    oxygen_mol: float
    co2_mol: float
    withdrawn: dict[str, float]
    removed_mass_g: float
    sampled_l: float

    @property
    def volume_l(self) -> float:
        return self.mass_g / self.density_g_per_l

    def concentration(self, species: str) -> float:
        return self.amounts[species] / self.volume_l

    def closure(self, opening: Reading) -> tuple[float, float, float]:
        supplied = dict(opening.amounts)
        feed = CASE["streams"]["feed"]
        for species in ("glucose", "xylose"):
            supplied[species] += self.feed_l * feed[f"{species}_g_per_l"]
        supplied["ammonia"] += self.base_g * CASE["streams"]["base"]["ammonia_mass_fraction"]
        recovered = {
            species: self.amounts[species] + self.withdrawn[species] for species in SPECIES
        }
        gas = (self.co2_mol, 0.0, 4 * self.oxygen_mol)
        carbon, nitrogen, electrons = (
            (_element(index, recovered) + gas_out) / _element(index, supplied)
            for index, gas_out in enumerate(gas)
        )
        return carbon, nitrogen, electrons


def _opening() -> Reading:
    medium, seed = (CASE["streams"][name] for name in ("batch_medium", "inoculum"))
    medium_l, seed_l = medium["volume_l"], seed["volume_l"]
    mass = medium_l * medium["density_g_per_l"] + seed_l * seed["density_g_per_l"]
    amounts = {species: seed_l * seed.get(f"{species}_g_per_l", 0.0) for species in SPECIES}
    amounts["glucose"] += medium_l * medium["glucose_g_per_l"]
    salt = medium_l * medium["ammonium_sulfate_g_per_l"]
    amounts["ammonia"] = 2 * salt * molar_mass("ammonia") / molar_mass("ammonium_sulfate")
    zeros = dict.fromkeys(SPECIES, 0.0)
    return Reading(mass, mass / (medium_l + seed_l), amounts, zeros, 0, 0, 0, 0, zeros, 0, 0)


def _feed_volume(left: float, right: float, feed: dict) -> float:
    start, plateau = feed["start_hour"], feed["constant_from_hour"]
    ramp_left, ramp_right = min(max(left, start), plateau), min(max(right, start), plateau)
    exponent = feed["exponent_per_h"]
    ramp = math.exp(exponent * (ramp_right - start)) - math.exp(exponent * (ramp_left - start))
    constant = (max(right, plateau) - max(left, plateau)) * math.exp(exponent * (plateau - start))
    return feed["initial_l_per_h"] * (ramp / exponent + constant)


def forward(feed_factor: float) -> list[Reading]:
    opening = _opening()
    readings = [opening]
    feed, base = (CASE["streams"][name] for name in ("feed", "base"))
    model, events, samples = (CASE[name] for name in ("model", "events", "samples"))
    sample_minutes = set(map(to_minute, samples["hours"]))
    partial = events["partial_harvest"]
    if partial["volume_basis"] != "whole_broth":
        raise ValueError("Partial harvest volume must be on a whole-broth basis")
    partial_minute = to_minute(partial["hour"])
    sample_l = samples["volume_ml"] / 1000
    batch_yield = model["batch_biomass_per_glucose"]
    growth = opening.amounts["biomass"]
    batch_glucose = opening.amounts["glucose"] - model["batch_glucose_reserve_g"]
    mu = math.log1p(batch_glucose * batch_yield / growth) / feed["start_hour"]
    for minute in range(to_minute(events["final_harvest"]["hour"])):
        previous = readings[-1]
        left, right = minute / 60, (minute + 1) / 60
        sampled = sample_l if minute in sample_minutes else 0.0
        draw = partial["volume_l"] if minute == partial_minute else 0.0
        removed_fraction = (sampled + draw) / previous.volume_l
        removed_g = removed_fraction * previous.mass_g
        withdrawn = {
            species: amount * removed_fraction for species, amount in previous.amounts.items()
        }
        remaining = {
            species: amount - withdrawn[species] for species, amount in previous.amounts.items()
        }
        feed_l = feed_factor * _feed_volume(left, right, feed)
        base_g = base["batch_g_per_h"] / 60 + base["fed_g_per_l_feed"] * feed_l
        glucose_in = feed_l * feed["glucose_g_per_l"]
        xylose_in = feed_l * feed["xylose_g_per_l"]
        xylose_used = xylose_in * model["xylose_consumed_fraction"]
        glucose_used = glucose_in
        production = left >= events["production_start"]["hour"]
        if left < feed["start_hour"]:
            biomass = remaining["biomass"] * math.expm1(mu / 60)
            glucose_used = biomass / batch_yield
        else:
            biomass_yield = (
                model["production_biomass_per_sugar"]
                if production
                else model["fed_biomass_per_sugar"]
            )
            biomass = (glucose_used + xylose_used) * biomass_yield
        sugar = glucose_used + xylose_used
        change = {
            "biomass": biomass,
            "glucose": -glucose_used,
            "xylose": -xylose_used,
            "threonine": sugar * model["production_threonine_per_sugar"] if production else 0.0,
            "acetate": sugar * model["acetate_per_sugar"],
        }
        change["ammonia"] = -_element(1, change) / WEIGHTS["ammonia"][1]
        co2 = -_element(0, change)
        oxygen = -_element(2, change) / 4
        additions = {
            "glucose": glucose_in,
            "xylose": xylose_in,
            "ammonia": base_g * base["ammonia_mass_fraction"],
        }
        amounts = {
            species: remaining[species] + change[species] + additions.get(species, 0.0)
            for species in SPECIES
        }
        reading = Reading(
            mass_g=(
                previous.mass_g
                - removed_g
                + feed_l * feed["density_g_per_l"]
                + base_g
                + oxygen * O2_G_PER_MOL
                - co2 * CO2_G_PER_MOL
                - CASE["gas"]["evaporation_g_per_h"] / 60
            ),
            density_g_per_l=opening.density_g_per_l
            + right * CASE["vessel"]["density_drift_g_per_l_h"],
            amounts=amounts,
            net_formed={
                species: previous.net_formed[species] + change[species] for species in SPECIES
            },
            feed_l=previous.feed_l + feed_l,
            base_g=previous.base_g + base_g,
            oxygen_mol=previous.oxygen_mol + oxygen,
            co2_mol=previous.co2_mol + co2,
            withdrawn={
                species: previous.withdrawn[species] + withdrawn[species] for species in SPECIES
            },
            removed_mass_g=previous.removed_mass_g + removed_g,
            sampled_l=previous.sampled_l + sampled,
        )
        assert (
            min(amounts.values()) >= 0
            and 0 <= oxygen < CASE["gas"]["inlet_mol_per_h"] / 60 * CASE["gas"]["inlet_o2_fraction"]
        )
        assert 0 < reading.volume_l < CASE["vessel"]["capacity_l"]
        readings.append(reading)
    return readings


def rate(readings: list[Reading], minute: int) -> tuple[float, float]:
    left, right = max(0, minute - 1), min(minute + 1, len(readings) - 1)
    factor = 60 / (right - left)
    return (
        (readings[right].oxygen_mol - readings[left].oxygen_mol) * factor,
        (readings[right].co2_mol - readings[left].co2_mol) * factor,
    )


def floor_mass(end: Reading) -> float:
    return end.mass_g - CASE["samples"]["volume_ml"] / 1000 * end.density_g_per_l


def _specific_rates(
    readings: list[Reading], hours: list[float], sample_l: float
) -> dict[str, float]:
    fits, events = CASE["rate_fits"], CASE["events"]
    if fits["estimator"] != "ordinary_least_squares_with_intercept":
        raise ValueError(f"Unsupported rate estimator: {fits['estimator']}")

    def fit_hours(name: str) -> list[float]:
        window = fits[name]
        start, end = (events[window[key]]["hour"] for key in ("start_event", "end_event"))
        return [hour for hour in hours if start <= hour <= end]

    growth_hours = fit_hours("mu")
    correction = 0.0
    logs = []
    for hour in growth_hours:
        point = readings[to_minute(hour)]
        logs.append(math.log(point.amounts["biomass"]) + correction)
        correction += math.log(point.volume_l / (point.volume_l - sample_l))

    # A minute starts after its withdrawals and ends at the next pre-withdrawal reading.
    biomass_hours = [0.0]
    for left, right in pairwise(readings):
        removed = right.withdrawn["biomass"] - left.withdrawn["biomass"]
        post_draw = left.amounts["biomass"] - removed
        exposure = (post_draw + right.amounts["biomass"]) / 120
        biomass_hours.append(biomass_hours[-1] + exposure)

    def formation_slope(name: str, species: str) -> float:
        minutes = list(map(to_minute, fit_hours(name)))
        start = minutes[0]
        start_formed = readings[start].net_formed[species]
        return linear_regression(
            [biomass_hours[minute] - biomass_hours[start] for minute in minutes],
            [readings[minute].net_formed[species] - start_formed for minute in minutes],
        ).slope

    return {
        "mu": linear_regression(growth_hours, logs).slope,
        "qp": formation_slope("qp", "threonine"),
        "qs": -formation_slope("qs", "glucose"),
    }


def truth(readings: list[Reading]) -> dict[str, float | list[float]]:
    hours = CASE["samples"]["hours"]
    draws = [readings[to_minute(hour)] for hour in hours]
    opening, end = draws[0], draws[-1]
    feed_hour = CASE["events"]["feed_start"]["hour"]
    induction_hour = CASE["events"]["production_start"]["hour"]
    induction = readings[to_minute(induction_hour)]
    duration = hours[-1] - hours[0]
    formed = end.net_formed
    product = formed["threonine"]
    glucose = -formed["glucose"]
    xylose = -formed["xylose"]
    carbon = glucose * WEIGHTS["glucose"][0] + xylose * WEIGHTS["xylose"][0]
    harvest_conc = end.concentration("threonine")
    partial = CASE["events"]["partial_harvest"]
    draw = readings[to_minute(partial["hour"])]
    recovered_product = (
        end.amounts["threonine"] + draw.concentration("threonine") * partial["volume_l"]
    )
    volume_hours = math.fsum(
        (left.volume_l + right.volume_l) / 120 for left, right in pairwise(readings)
    )
    sample_l = CASE["samples"]["volume_ml"] / 1000
    fed_draws = [point for hour, point in zip(hours, draws, strict=True) if hour >= feed_hour]

    def bound_yield(bound: float) -> float:
        extra_residual = (bound - end.concentration("glucose")) * end.volume_l + math.fsum(
            (bound - point.concentration("glucose")) * sample_l for point in fed_draws[:-1]
        )
        extra_residual += (bound - draw.concentration("glucose")) * partial["volume_l"]
        return product / (glucose - extra_residual)

    gas_rates = [rate(readings, to_minute(hour)) for hour in CASE["gas_knot_hours"]]

    closures = [point.closure(opening) for point in draws[1:]]
    end_mass_formed = (
        opening.mass_g
        + end.feed_l * CASE["streams"]["feed"]["density_g_per_l"]
        + end.base_g
        + end.oxygen_mol * O2_G_PER_MOL
        - end.co2_mol * CO2_G_PER_MOL
        - end.removed_mass_g
        - duration * CASE["gas"]["evaporation_g_per_h"]
    )
    return {
        "productivity_a": (recovered_product - opening.amounts["threonine"])
        / (duration * end.volume_l),
        "productivity_c": product / volume_hours,
        "productivity_production": (recovered_product - induction.amounts["threonine"])
        / ((hours[-1] - induction_hour) * end.volume_l),
        "sample_share": len(draws) * sample_l / end.volume_l,
        "yield_glucose_consumed": product / glucose,
        "yield_glucose_supplied": product
        / (opening.amounts["glucose"] + end.feed_l * CASE["streams"]["feed"]["glucose_g_per_l"]),
        "yield_glucose_at_zero": bound_yield(0.0),
        "yield_glucose_at_bound": bound_yield(CASE["resolution"]["glucose_quantification_g_per_l"]),
        "yield_xylose_consumed": (product - readings[to_minute(feed_hour)].net_formed["threonine"])
        / xylose,
        "yield_production": (product - induction.net_formed["threonine"])
        / (glucose + induction.net_formed["glucose"]),
        "yield_carbon_with_ash": formed["biomass"] * WEIGHTS["biomass"][0] / carbon,
        "yield_carbon_without_ash": formed["biomass"] / (molar_mass("biomass") * carbon),
        "carbon_closure": closures[-1][0],
        "nitrogen_closure": closures[-1][1],
        "electron_closure": closures[-1][2],
        "carbon_closure_curve": [row[0] for row in closures],
        "nitrogen_closure_curve": [row[1] for row in closures],
        "electron_closure_curve": [row[2] for row in closures],
        "mass_closure": end_mass_formed / (floor_mass(end) + sample_l * end.density_g_per_l),
        "our": [oxygen for oxygen, _ in gas_rates],
        "cer": [co2 for _, co2 in gas_rates],
        "rq": [co2 / oxygen for oxygen, co2 in gas_rates],
        "cumulative_o2": end.oxygen_mol,
        "cumulative_co2": end.co2_mol,
        **_specific_rates(readings, hours, sample_l),
        "harvest_titer": harvest_conc,
        "feed_delivery_agreement": 0.0,
        "base_delivery_agreement": 0.0,
    }
