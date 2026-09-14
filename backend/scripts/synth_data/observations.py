"""Observation relationships and disclosed model ledgers for synthetic artifacts."""

from __future__ import annotations

from bisect import bisect_left

from scripts.synth_data.models import SamplePoint

PRODUCT = "Product Concentration (g/L)"
VOLUME = "Vessel Volume (L)"
DCW = "Dry Cell Weight (g/L)"
VCD = "Viable Cell Density (10^6 cells/mL)"
IVCD = "IVCD (10^6 cell day/mL)"
QP = "Cell Specific Productivity (pg/cell/day)"
DERIVED = {"Product (kg)", "Productivity (g/L/h)", "Yield (%)", IVCD, QP}


def observation_contract(model_key: str) -> dict:
    """Return explicit assay aliases, carbon inventories, and yield definitions."""
    substrates = {"Glucose (g/L)": 6 / 180.156, "Acetate (g/L)": 2 / 60.052}
    feeds = {"Glucose Delivered (kg)": 6 / 180.156}
    yield_substrates = ["Glucose (g/L)"]
    biomass, biomass_factor, product_factor = DCW, 1 / 24.63, 1 / 22.34
    alias = None
    yield_basis = "net_biomass_mass_per_substrate_disappearance"
    if model_key == "pichia_methanol":
        substrates = {"Glycerol (g/L)": 3 / 92.094, "Methanol (g/L)": 1 / 32.042}
        feeds = {"Glycerol Delivered (kg)": 3 / 92.094, "Methanol Delivered (kg)": 1 / 32.042}
        yield_substrates = list(substrates)
    elif model_key == "yeast_ethanol":
        substrates = {"Glucose (g/L)": 6 / 180.156, "Glycerol (g/L)": 3 / 92.094}
        alias, product_factor = "Ethanol (g/L)", 2 / 46.069
        yield_basis = "retained_product_per_theoretical_glucose_yield"
    elif model_key == "penicillium_penicillin":
        substrates = {"Glucose (g/L)": 6 / 180.156, "Lactose (g/L)": 12 / 342.297}
        yield_substrates = list(substrates)
        alias, product_factor = "Penicillin (g/L)", 16 / 334.39
        yield_basis = "retained_product_mass_per_substrate_disappearance"
    elif model_key == "cho_fed_batch":
        substrates = {
            "Glucose (g/L)": 6 / 180.156,
            "Lactate (g/L)": 3 / 90.078,
            "Amino Acids (g/L)": 1 / 25.43,
            "Glutamine (mM)": 5 / 1000,
            "Dead Cells (g/L)": 1 / 24.63,
        }
        feeds.update({"Amino Acids Delivered (kg)": 1 / 25.43,
                      "Glutamine Delivered (kg)": 5 / 146.146})
        biomass, biomass_factor = VCD, 0.35 / 24.63
        yield_substrates = ["Glucose (g/L)", "Amino Acids (g/L)"]
        yield_basis = "retained_product_mass_per_substrate_disappearance"
    elif model_key not in {"ecoli_glucose", "ecoli_glucose_baseline", "ecoli_recombinant", "bacillus_secreted"}:
        raise ValueError(f"No observation contract for {model_key}")
    return {
        "aliases": {PRODUCT: alias} if alias else {},
        "substrate_carbon_mol_per_unit": substrates,
        "feed_carbon_mol_per_g": feeds,
        "biomass_column": biomass,
        "biomass_carbon_mol_per_unit": biomass_factor,
        "product_carbon_mol_per_g": product_factor,
        "yield_substrates": yield_substrates,
        "yield_feeds": [key for key in feeds if key != "Glutamine Delivered (kg)"],
        "yield_basis": yield_basis,
        "yield_theoretical_g_per_g": 2 * 46.069 / 180.156 if alias == "Ethanol (g/L)" else 1.0,
    }


def value_at(series: dict[str, list[SamplePoint]], metric: str, time_h: float) -> float | None:
    """Interpolate observed values without extrapolating beyond available assays."""
    points = [p for p in series[metric] if p.value is not None]
    if not points or time_h < points[0].time_h or time_h > points[-1].time_h:
        return None
    index = bisect_left([p.time_h for p in points], time_h)
    right = points[index]
    if right.time_h == time_h:
        return right.value
    left = points[index - 1]
    return left.value + (right.value - left.value) * (time_h - left.time_h) / (right.time_h - left.time_h)


def derive_observations(series: dict[str, list[SamplePoint]], contract: dict,
                        ledgers: dict[str, list[SamplePoint]]) -> None:
    """Calculate reported metrics from observed inputs and explicitly unobserved ledgers."""
    for alias, measured in contract["aliases"].items():
        series[alias] = [point.model_copy() for point in series[measured]]
    sources = {**ledgers, **series}
    if IVCD in series:
        total = 0.0
        points = series[VCD]
        integral = []
        for index, point in enumerate(points):
            if index:
                previous = points[index - 1]
                total += (previous.value + point.value) * (point.time_h - previous.time_h) / 48.0
            integral.append(SamplePoint(time_h=point.time_h, value=round(total, 5)))
        series[IVCD] = integral
        sources[IVCD] = integral
    for metric in ("Product (kg)", "Productivity (g/L/h)", QP, "Yield (%)"):
        if metric not in series:
            continue
        derived = []
        for point in series[metric]:
            t = point.time_h
            value = None
            if point.value is not None:
                p = value_at(sources, PRODUCT, t)
                v = value_at(sources, VOLUME, t)
                if metric == "Product (kg)" and p is not None and v is not None:
                    value = p * v / 1000.0
                elif metric == "Productivity (g/L/h)" and p is not None:
                    value = p / t if t else 0.0
                elif metric == QP and p is not None:
                    ivcd = value_at(sources, IVCD, t)
                    value = p * 1000 / ivcd if ivcd and ivcd > 0.05 else 0.0
                elif metric == "Yield (%)":
                    value = _yield(sources, contract, t)
            derived.append(SamplePoint(time_h=t, value=None if value is None else round(value, 5)))
        series[metric] = derived


def _yield(sources: dict, contract: dict, t: float) -> float | None:
    substrates = contract["yield_substrates"]
    feeds = contract["yield_feeds"]
    required = [VOLUME, *substrates, *feeds]
    if any(value_at(sources, key, t) is None for key in required):
        return None
    v0, v = value_at(sources, VOLUME, 0), value_at(sources, VOLUME, t)
    consumed = (sum(value_at(sources, key, 0) for key in substrates) * v0
                + sum(value_at(sources, key, t) for key in feeds) * 1000
                - sum(value_at(sources, key, t) for key in substrates) * v)
    if consumed <= 0:
        return None
    if contract["yield_basis"].startswith("net_biomass"):
        x, x0 = value_at(sources, DCW, t), value_at(sources, DCW, 0)
        if x is None or x0 is None:
            return None
        numerator = max(x * v - x0 * v0, 0)
    else:
        p = value_at(sources, PRODUCT, t)
        if p is None:
            return None
        numerator = p * v
    return 100 * numerator / consumed / contract["yield_theoretical_g_per_g"]
