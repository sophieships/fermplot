"""Conservation and relationship checks on serialized synthetic measurements.

These checks are conditional on disclosed latent ledgers and assumed elemental
compositions. They do not establish empirical biological validity.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from bisect import bisect_left
from pathlib import Path

from scripts.synth_data.models import SamplePoint
from scripts.synth_data.observations import DCW, IVCD, PRODUCT, QP, VCD, VOLUME, observation_contract, value_at
from scripts.synth_data.sensors import DEFAULT_OFFLINE, OFFLINE_SPECS


def balance_evidence(rows: list[dict[str, float]], series: dict, model_key: str) -> dict:
    """Export every missing balance input separately from uploadable observations."""
    contract = observation_contract(model_key)
    required = {"Byproduct Carbon (mol)", "Sampled Carbon (mol)", "Airflow (vvm)",
                "Inlet O2 Fraction", *contract["substrate_carbon_mol_per_unit"],
                *contract["feed_carbon_mol_per_g"]}
    times = sorted({point.time_h for points in series.values() for point in points})
    dense_times = [row["Time (h)"] for row in rows]
    selected = [rows[min(bisect_left(dense_times, t - 1e-9), len(rows) - 1)] for t in times]
    ledgers = {key: [{"time_h": t, "value": row[key]} for t, row in zip(times, selected)]
               for key in sorted(required - series.keys())}
    return {
        "schema_version": 1,
        "contract": contract,
        "unobserved_model_ledgers": ledgers,
        "scope": "CSV observations plus explicitly unobserved model ledgers; not empirical biological validation",
        "uncertainty": "Conservative six-sigma assay/probe bounds plus quantization, drift and observed-grid integration variation; latent ledgers treated as exact assumptions",
        "elemental_basis": "Fixed formula masses (g/mol); biomass CH1.8O0.5N0.2=24.63, protein CH1.58O0.31N0.27=22.34; CHO cell dry mass 0.35 g per density unit. Assumptions, not fitted validation evidence.",
        "derived_basis": "Aliases share one named assay. Product mass uses interpolated observed volume; productivity uses elapsed hours; IVCD trapezoid integrates observed VCD in days; qP is retained titer/IVCD. Yield uses substrate disappearance (includes sampling), net retained biomass or retained product as specified, and disclosed latent feed/pools where unavailable.",
    }


def read_observed_csv(path: Path, groups: list[dict]) -> dict[str, list[SamplePoint]]:
    """Read each serialized metric against its own multi-frequency time column."""
    series = {metric: [] for group in groups for metric in group["metrics"]}
    with path.open(newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            for group in groups:
                raw_time = row[group["time_column"]]
                if raw_time == "":
                    continue
                t = float(raw_time)
                for metric in group["metrics"]:
                    raw = row[metric]
                    series[metric].append(SamplePoint(time_h=t, value=None if raw == "" else float(raw)))
    return series


def audit_serialized_artifact(csv_path: Path, truth_path: Path) -> dict:
    """Re-read CSV and sidecar and return arithmetic, gas and carbon audit evidence."""
    truth = json.loads(truth_path.read_text())
    evidence = truth["balance_evidence"]
    contract = observation_contract(truth["model_key"])
    if evidence["contract"] != contract:
        raise ValueError("Balance evidence contract does not match model")
    observed = read_observed_csv(csv_path, truth["series_groups"])
    ledgers = {key: [SamplePoint.model_validate(point) for point in points]
               for key, points in evidence["unobserved_model_ledgers"].items()}
    if observed.keys() & ledgers.keys():
        raise ValueError("Unobserved ledgers must not replace CSV observations")
    failures = []
    for metric, points in observed.items():
        times = [p.time_h for p in points]
        if any(b <= a for a, b in zip(times, times[1:])):
            failures.append(f"{metric}: non-increasing timestamps")
        if any(p.value is not None and (not math.isfinite(p.value) or p.value < 0) for p in points):
            failures.append(f"{metric}: nonfinite or negative measurement")
    if failures:
        return {"passed": False, "failures": failures, "scope": evidence["scope"]}
    sources = {**ledgers, **observed}
    relationships = _relationships(observed, sources, contract)
    carbon = _carbon(sources, observed, contract)
    gas = _gas(sources, observed)
    return {
        "passed": not relationships and carbon["passed"] and gas["passed"],
        "csv_sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
        "scope": evidence["scope"],
        "unobserved_model_ledgers": sorted(ledgers),
        "relationship_failures": relationships,
        "carbon": carbon,
        "offgas": gas,
    }


def _relationships(observed: dict, sources: dict, contract: dict) -> list[str]:
    failures = []
    for alias, measured in contract["aliases"].items():
        if observed[alias] != observed[measured]:
            failures.append(f"{alias}: differs from {measured}")
    integral = {}
    if VCD in observed:
        area = 0.0
        for index, point in enumerate(observed[VCD]):
            if index:
                previous = observed[VCD][index - 1]
                if point.value is None or previous.value is None:
                    failures.append("IVCD: missing observed VCD")
                    break
                area += (point.time_h - previous.time_h) / 24 * (point.value + previous.value) / 2
            integral[point.time_h] = area
    for metric in ("Product (kg)", "Productivity (g/L/h)", IVCD, QP, "Yield (%)"):
        for point in observed.get(metric, []):
            if point.value is None:
                continue
            t = point.time_h
            p, v = value_at(sources, PRODUCT, t), value_at(sources, VOLUME, t)
            if metric == "Product (kg)":
                expected = None if p is None or v is None else p * v * 0.001
            elif metric == "Productivity (g/L/h)":
                expected = None if p is None else p / t if t else 0.0
            elif metric == IVCD:
                expected = integral.get(t)
            elif metric == QP:
                cell_days = value_at(sources, IVCD, t)
                expected = None if p is None else 1000 * p / cell_days if cell_days and cell_days > 0.05 else 0.0
            else:
                volume0 = value_at(sources, VOLUME, 0)
                names = contract["yield_substrates"]
                feed_names = contract["yield_feeds"]
                inputs = [value_at(sources, name, t) for name in [*names, *feed_names]]
                if v is None or any(value is None for value in inputs):
                    expected = None
                else:
                    disappearance = sum(value_at(sources, name, 0) * volume0 - value_at(sources, name, t) * v for name in names)
                    disappearance += 1000 * sum(value_at(sources, name, t) for name in feed_names)
                    if contract["yield_basis"].startswith("net_biomass"):
                        retained = max(0, value_at(sources, DCW, t) * v - value_at(sources, DCW, 0) * volume0)
                    else:
                        retained = None if p is None else p * v
                    expected = None if retained is None or disappearance <= 0 else retained / disappearance * 100 / contract["yield_theoretical_g_per_g"]
            if expected is None or abs(point.value - expected) > 2e-5:
                failures.append(f"{metric} at {t:g} h: inconsistent observed derivation")
    return failures


def _error(metric: str, value: float, observed: dict) -> float:
    if metric not in observed:
        return 0.0
    if metric == VOLUME:
        return abs(value) * 0.003 + 0.001
    if "Delivered" in metric:
        return max(0.0005, abs(value) * 0.001)
    if metric == "CER (mmol/L*hr)" or metric == "OUR (mmol/L*hr)":
        return abs(value) * 0.15 + 0.06
    spec = OFFLINE_SPECS.get(metric, DEFAULT_OFFLINE)
    sd = spec.cv * abs(value)
    if spec.max_sd is not None:
        sd = min(sd, spec.max_sd)
    return 6 * sd + 2 * spec.loq + 10 ** -spec.decimals


def _carbon(sources: dict, observed: dict, contract: dict) -> dict:
    t0, tf = observed[VOLUME][0].time_h, observed[VOLUME][-1].time_h
    terms = {}
    error = 0.0
    def pool(metric: str, t: float, factor: float) -> float:
        nonlocal error
        c, v = value_at(sources, metric, t), value_at(sources, VOLUME, t)
        if c is None or v is None:
            raise ValueError(f"Missing balance endpoint: {metric} at {t}")
        error += factor * (_error(metric, c, observed) * abs(v) + abs(c) * _error(VOLUME, v, observed))
        return c * v * factor
    input_c = residual = 0.0
    for metric, factor in contract["substrate_carbon_mol_per_unit"].items():
        input_c += pool(metric, t0, factor)
        residual += pool(metric, tf, factor)
    biomass = contract["biomass_column"]
    input_c += pool(biomass, t0, contract["biomass_carbon_mol_per_unit"])
    for metric, factor in contract["feed_carbon_mol_per_g"].items():
        feed = value_at(sources, metric, tf)
        if feed is None:
            raise ValueError(f"Missing delivered balance endpoint: {metric}")
        input_c += feed * 1000 * factor
        error += _error(metric, feed, observed) * 1000 * factor
    terms["residual_carbon_mol"] = residual
    terms["biomass_carbon_mol"] = pool(biomass, tf, contract["biomass_carbon_mol_per_unit"])
    terms["product_carbon_mol"] = pool(PRODUCT, tf, contract["product_carbon_mol_per_g"])
    co2 = discretization = 0.0
    for a, b in zip(observed["CER (mmol/L*hr)"], observed["CER (mmol/L*hr)"][1:]):
        va, vb = value_at(sources, VOLUME, a.time_h), value_at(sources, VOLUME, b.time_h)
        if a.value is None or b.value is None or va is None or vb is None:
            raise ValueError("Missing serialized gas integration input")
        dt = b.time_h - a.time_h
        fa, fb = a.value * va / 1000, b.value * vb / 1000
        co2 += (fa + fb) * dt / 2
        discretization += abs(fb - fa) * dt / 2
        error += dt / 2000 * (_error("CER (mmol/L*hr)", a.value, observed) * va + _error("CER (mmol/L*hr)", b.value, observed) * vb + abs(a.value) * _error(VOLUME, va, observed) + abs(b.value) * _error(VOLUME, vb, observed))
    terms["co2_carbon_mol"] = co2
    for metric in ("Byproduct Carbon (mol)", "Sampled Carbon (mol)"):
        terms[metric] = value_at(sources, metric, tf)
    accounted = sum(terms.values())
    tolerance = error + discretization + 1e-4
    return {"passed": abs(input_c - accounted) <= tolerance, "input_carbon_mol": input_c,
            "accounted_carbon_mol": accounted, "terms": terms,
            "residual_mol": input_c - accounted, "tolerance_mol": tolerance,
            "observation_uncertainty_mol": error, "grid_variation_allowance_mol": discretization}


def _gas(sources: dict, observed: dict) -> dict:
    worst = 0.0
    failures = 0
    for point in observed["O2 (%)"]:
        t, oxygen = point.time_h, point.value
        co2 = value_at(sources, "CO2 (%)", t)
        if oxygen is None or co2 is None:
            failures += 1
            continue
        inlet = value_at(sources, "Inlet O2 Fraction", t)
        flow = value_at(sources, "Airflow (vvm)", t) * 60 / 22.4
        inert_fraction = 1 - oxygen / 100 - co2 / 100
        if inert_fraction <= 0 or oxygen > 100 or co2 > 100:
            failures += 1
            continue
        outlet = flow * (1 - inlet - 0.0004) / inert_fraction
        our = (flow * inlet - outlet * oxygen / 100) * 1000
        cer = (outlet * co2 / 100 - flow * 0.0004) * 1000
        # Percentage-point probe errors amplify at high aeration and low respiration.
        o2_bound, co2_bound = 0.16 / 100, (0.08 + 0.01 * co2) / 100
        outlet_bound = outlet * (o2_bound + co2_bound) / inert_fraction
        for metric, reconstructed, bound in (
            ("OUR (mmol/L*hr)", our, 1000 * (outlet * o2_bound + oxygen / 100 * outlet_bound)),
            ("CER (mmol/L*hr)", cer, 1000 * (outlet * co2_bound + co2 / 100 * outlet_bound)),
        ):
            rate = value_at(sources, metric, t)
            if rate is None:
                failures += 1
                continue
            ratio = abs(rate - reconstructed) / (bound + _error(metric, rate, observed))
            worst = max(worst, ratio)
            failures += ratio > 1
    return {"passed": failures == 0, "failed_comparisons": failures, "max_uncertainty_ratio": worst}
