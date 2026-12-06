"""Recompute the pilot ledger from the declared case and its instrument files."""

import argparse
import csv
import json
import tomllib
from bisect import bisect_left
from contextlib import closing
from datetime import datetime, timedelta
from fractions import Fraction
from functools import cache
from itertools import accumulate, pairwise
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import load_workbook


def elapsed(stamp, origin):
    micros = (datetime.fromisoformat(stamp) - origin) // timedelta(microseconds=1)
    return Fraction(micros, 3_600_000_000)


class Series:
    """A native clock with linear interpolation inside its measured interval."""

    def __init__(self, hours, values):
        self.hours = tuple(hours)
        self.values = tuple(values)
        if len(self.hours) != len(self.values) or any(b <= a for a, b in pairwise(self.hours)):
            raise ValueError("A series needs one value per strictly increasing timestamp")

    def __call__(self, hour):
        i = bisect_left(self.hours, hour)
        if i < len(self.hours) and self.hours[i] == hour:
            return self.values[i]
        if i == 0 or i == len(self.hours):
            raise ValueError(f"No bracket at {hour} h")
        a, b = self.hours[i - 1 : i + 1]
        left, right = self.values[i - 1 : i + 1]
        return left + (right - left) * (hour - a) / (b - a)


def integral(hours, values):
    steps = (
        (b - a) * (left + right) / 2
        for (a, b), (left, right) in zip(pairwise(hours), pairwise(values), strict=True)
    )
    return dict(zip(hours, accumulate(steps, initial=Fraction(0)), strict=True))


def sheet_rows(archive, sheet):
    # OOXML stores decimal text. openpyxl resolves shared strings but rounds numeric cells.
    xml = ElementTree.fromstring(archive.read(sheet._worksheet_path))
    decimals = {
        cell.attrib["r"]: Fraction(cell.findtext("{*}v"))
        for cell in xml.iterfind(".//{*}c")
        if cell.get("t", "n") == "n"
    }
    rows = sheet.iter_rows()
    headers = [cell.value for cell in next(rows)]
    return [
        dict(zip(headers, (decimals.get(c.coordinate, c.value) for c in row), strict=True))
        for row in rows
    ]


def controller(path, origin):
    with path.open(newline="") as file:
        rows = list(csv.DictReader(file, delimiter=";"))
    hours = [elapsed(row["Timestamp"], origin) for row in rows]

    @cache
    def signal(column):
        return Series(hours, (Fraction(row[column].replace(",", ".")) for row in rows))

    return signal


def cedex(path):
    assays = {}
    with path.open(newline="") as file:
        for row in csv.reader(file, delimiter="\t"):
            if row[0] == "40":
                key = (row[2], row[6], row[8])
                if key in assays:
                    raise ValueError(f"Repeated Cedex result {key}")
                assays[key] = row[10]
    return assays


def gas_exchange(gas, signal, start, endpoints, knots):
    """Apply the dry inert balance on each prefix's native gas knots (reactor-gas, Clocks)."""
    if gas["basis"] != "dry":
        raise ValueError("Dry gas fractions are required")
    oxygen, carbon = gas["inlet_o2_fraction"], gas["inlet_co2_fraction"]
    flow = signal("Air flow (mol/h)")
    uptake, release = {}, {}
    for t in {*flow.hours, start, *endpoints, *knots}:
        o2, co2 = signal("O2 out (%)")(t) / 100, signal("CO2 out (%)")(t) / 100
        outlet = flow(t) * (1 - oxygen - carbon) / (1 - o2 - co2)
        uptake[t] = flow(t) * oxygen - outlet * o2
        release[t] = outlet * co2 - flow(t) * carbon
    totals = {}
    for end in endpoints:
        times = [start, *(t for t in flow.hours if start < t < end), end]
        totals[end] = tuple(
            integral(times, (rates[t] for t in times))[end] for rates in (uptake, release)
        )
    return uptake, release, totals


class Run:
    """Opening inventories, deliveries and withdrawals on the vessel clock."""

    def __init__(self, case, files):
        self.streams = case["streams"]
        self.formulas = case["composition"]
        self.evaporation = case["gas"]["evaporation_g_per_h"]
        if not case["vessel"]["mass_tared"] or case["vessel"]["reading_order"] != "before":
            raise ValueError("Expected a tared, pre-withdrawal scale")
        names = case["files"]
        self.signal = controller(files / names["controller"]["name"], case["start"])
        self.mass = self.signal("Broth mass (g)")
        assays = cedex(files / names["cedex"]["name"])
        path = files / names["offline"]["name"]
        with ZipFile(path) as archive, closing(load_workbook(path, read_only=True)) as book:
            rows = sheet_rows(archive, book[names["offline"]["samples_sheet"]])
        self.hours = [elapsed(r["Draw time"], case["start"]) for r in rows]
        if any(r["Withdrawal kind"] != case["samples"]["kind"] for r in rows):
            raise ValueError("Expected analytical samples on the sample sheet")
        self.samples = {
            t: r["Sample volume (mL)"] / 1000 for t, r in zip(self.hours, rows, strict=True)
        }
        draw = case["events"]["partial_harvest"]
        self.withdrawals = [*self.samples.items(), (draw["hour"], draw["volume_l"])]
        self.density = Series(self.hours, (r["Density (g/L)"] for r in rows))
        self.conc = {
            species: Series(self.hours, (r[column + " (g/L)"] for r in rows))
            for species, column in (
                ("threonine", "Threonine"),
                ("biomass", "DCW"),
                ("xylose", "Xylose"),
                ("acetate", "Acetate"),
            )
        }
        self.limits = {}
        glucose, ammonia = [], []
        ammonia_per_millimole = self.molar_mass("ammonia") / 1000
        for hour, row in zip(self.hours, rows, strict=True):
            code = row["Sample code"]
            ammonia.append(Fraction(assays[code, "NH3B", "mM"]) * ammonia_per_millimole)
            reported = assays[code, "GLC3B", "g/L"]
            if reported.startswith("<"):
                self.limits[hour] = Fraction(reported[1:].strip())
                glucose.append(Fraction(0))
            else:
                glucose.append(Fraction(reported))
        self.conc["ammonia"] = Series(self.hours, ammonia)
        self.conc["glucose"] = Series(self.hours, glucose)

    def molar_mass(self, species):
        mass = self.formulas["atomic_mass_g_per_mol"]
        return sum(count * mass[atom] for atom, count in self.formulas[species].items())

    def volume(self, t):
        return self.mass(t) / self.density(t)

    def pump(self, stream, a, b):
        total = self.signal(self.streams[stream]["primary"] + " (mL)")
        return (total(b) - total(a)) / 1000

    def pumped_mass(self, stream, a, b):
        return self.pump(stream, a, b) * self.streams[stream]["density_g_per_l"]

    def delivered(self, species, a, b):
        if species == "ammonia":
            return self.pumped_mass("base", a, b) * self.streams["base"]["ammonia_mass_fraction"]
        return self.pump("feed", a, b) * self.streams["feed"].get(species + "_g_per_l", 0)

    def withdrawn(self, a, b, per_liter):
        # The right endpoint's draw is still in a pre-event inventory, so use [a, b).
        return sum(v * per_liter(t) for t, v in self.withdrawals if a <= t < b)

    def terms(self, species, a, b, glucose=None):
        """Input and retained-plus-removed amounts between two pre-withdrawal readings."""
        c = glucose if species == "glucose" and glucose is not None else self.conc[species]
        supplied = self.volume(a) * c(a) + self.delivered(species, a, b)
        return supplied, self.volume(b) * c(b) + self.withdrawn(a, b, c)

    def formed(self, species, a, b, glucose=None):
        supplied, recovered = self.terms(species, a, b, glucose)
        return recovered - supplied

    def glucose_at_limits(self, selected):
        low = self.conc["glucose"]
        return Series(self.hours, (low(t) + selected.get(t, 0) for t in self.hours))

    def glucose_bounds(self, statistic):
        # An affine statistic reaches its extrema by taking each censored input to its own endpoint.
        base = statistic(self.conc["glucose"])
        low = high = base
        for hour, limit in self.limits.items():
            delta = statistic(self.glucose_at_limits({hour: limit})) - base
            low += min(0, delta)
            high += max(0, delta)
        return low, high


def element_weight(run, species, element, ash):
    """Moles per gram, using the glossary's degree of reduction and ash-free formula."""
    factors = {
        "carbon": {"C": 1},
        "nitrogen": {"N": 1},
        "electrons": {"C": 4, "H": 1, "O": -2, "N": -3, "S": 6},
    }[element]
    count = sum(factors.get(atom, 0) * n for atom, n in run.formulas[species].items())
    organic = 1 - ash if species == "biomass" else 1
    return count * organic / run.molar_mass(species)


def natural_log(value):
    """Evaluate ln by the atanh series on a binary-reduced argument (NIST DLMF 4.6.4)."""

    def series(x):
        z = (x - 1) / (x + 1)
        return 2 * sum(z**k / k for k in range(1, 81, 2))

    power = value.numerator.bit_length() - value.denominator.bit_length()
    return series(value / Fraction(2) ** power) + power * series(Fraction(2))


def slope(x, y):
    """Equal-weight least squares with an intercept, scientific-specifications, Windowed rates."""
    if len(x) < 3:
        raise ValueError("A fitted rate requires three observations")
    center = sum(x) / len(x)
    return sum((t - center) * v for t, v in zip(x, y, strict=True)) / sum(
        (t - center) ** 2 for t in x
    )


def bounds(low, high):
    if low == high:
        return {"value": low}
    return {
        "lower": low,
        "upper": high,
        "reason": "GLC3B is left-censored. Only bounds are identifiable.",
    }


def productivity(run, a, b):
    # The final-volume convention (#337) credits recovered product from earlier harvests.
    sampled = sum(v * run.conc["threonine"](t) for t, v in run.samples.items() if a <= t < b)
    gain = run.formed("threonine", a, b) - sampled
    return gain / (run.volume(b) * (b - a))


WITHDRAWALS = "Broth mass / Samples Density, Sample volume and partial harvest."


def record_yields(run, start, feed, production, end, put):
    def product_yield(name, value, denominator, a=start):
        note = f"Threonine formed per {denominator}. Feed pump total and sugar strengths. {WITHDRAWALS}"
        put("yield_" + name, "g/g", note, value, a)

    made = run.formed("threonine", start, end)
    maximum = -run.formed("glucose", start, end)
    minimum = -run.formed("glucose", start, end, run.glucose_at_limits(run.limits))
    # The supplied basis counts the stated charges and metered feed (initial–final component balance).
    charged = sum(
        s["volume_l"] * s.get("glucose_g_per_l", 0)
        for s in run.streams.values()
        if s["kind"] == "initial_charge" and s["hour"] <= start
    )
    sugar_in = charged + run.delivered("glucose", start, end)
    product_yield("glucose_consumed", bounds(made / maximum, made / minimum), "GLC3B consumed")
    product_yield("glucose_supplied", made / sugar_in, "glucose in the medium, inoculum and feed")
    product_yield("glucose_at_zero", made / maximum, "GLC3B consumed at zero residual")
    product_yield("glucose_at_bound", made / minimum, "GLC3B consumed at its reporting limit")
    xylose_yield = run.formed("threonine", feed, end) / -run.formed("xylose", feed, end)
    product_yield("xylose_consumed", xylose_yield, "Samples Xylose consumed", feed)
    made = run.formed("threonine", production, end)
    low, high = run.glucose_bounds(lambda g: -run.formed("glucose", production, end, g))
    product_yield("production", bounds(made / high, made / low), "GLC3B consumed", production)
    # Biomass carbon yield is net biomass C-mol per C-mol consumed from all carbon substrates.
    xylose = -run.formed("xylose", start, end) * element_weight(run, "xylose", "carbon", 0)
    glucose = element_weight(run, "glucose", "carbon", 0)
    for label, ash in (("with", run.formulas["biomass_ash_mass_fraction"]), ("without", 0)):
        formed = run.formed("biomass", start, end) * element_weight(run, "biomass", "carbon", ash)
        result = bounds(
            formed / (xylose + maximum * glucose), formed / (xylose + minimum * glucose)
        )
        note = "DCW, GLC3B, Xylose, Feed pump total, feed strengths and formulas."
        put(f"yield_carbon_{label}_ash", "C-mol/C-mol", f"{note} {WITHDRAWALS}", result)


def specific_rates(run, start, feed, production, end, biomass_integral):
    biomass = run.conc["biomass"]
    hours = [t for t in run.hours if start <= t <= feed and biomass(t) > 0]
    corrected = [
        natural_log(biomass(t) * run.volume(t))
        + run.withdrawn(start, t, lambda h: 1 / run.volume(h))
        for t in hours
    ]
    mu = slope(hours, corrected)
    hours = [t for t in run.hours if production <= t <= end]
    exposure = [biomass_integral[t] - biomass_integral[production] for t in hours]
    # Engasser and Ghoul, Principles of Fermentation Engineering §1.3.2: dP/dt = qP X V.
    qp = slope(exposure, [run.formed("threonine", production, t) for t in hours])
    qs = run.glucose_bounds(
        lambda g: slope(exposure, [-run.formed("glucose", production, t, g) for t in hours])
    )
    return mu, qp, bounds(*qs)


def closure(run, element, start, end, gas, glucose):
    o2, co2 = gas[end]
    recovered = {"nitrogen": 0, "carbon": co2, "electrons": 4 * o2}[element]
    supplied = 0
    for species in run.conc:
        weight = element_weight(run, species, element, run.formulas["biomass_ash_mass_fraction"])
        incoming, outgoing = run.terms(species, start, end, glucose)
        supplied += weight * incoming
        recovered += weight * outgoing
    return recovered / supplied


def mass_closure(run, a, b, o2, co2):
    added = sum(run.pumped_mass(s, a, b) for s in ("feed", "base"))
    removed = run.withdrawn(a, b, run.density)
    gas_mass = o2 * run.molar_mass("oxygen") - co2 * run.molar_mass("carbon_dioxide")
    end_mass = run.mass(a) + added + gas_mass - removed - (b - a) * run.evaporation
    return end_mass / run.mass(b)


def results(run, case):
    start, feed, production, end = (
        case["events"][k]["hour"]
        for k in ("inoculation", "feed_start", "production_start", "final_harvest")
    )
    hours = [t for t in run.hours if start < t <= end]
    if any(t not in run.hours for t in (start, feed, production, end)):
        raise ValueError("Missing assay at a declared window endpoint")
    clock = sorted({start, end} | {t for t in (*run.mass.hours, *hours) if start <= t <= end})
    volume_time = integral(clock, map(run.volume, clock))
    biomass_time = integral(clock, (run.volume(t) * run.conc["biomass"](t) for t in clock))
    knots = case["gas_knot_hours"]
    our, cer, gas_totals = gas_exchange(case["gas"], run.signal, start, hours, knots)
    o2, co2 = gas_totals[end]
    output = {}

    def put(name, unit, note, result, first=start, last=end, *, times=None):
        entry = {"unit": unit, "interval_hours": [first, last], "note": note}
        if times is not None:
            entry["hours"] = times
        entry.update(result if isinstance(result, dict) else {"value": result})
        output[name] = entry

    recovery = "Threonine, Broth mass / Density and the partial harvest."
    for name, first in (("productivity_a", start), ("productivity_production", production)):
        put(name, "g/(L*h)", recovery, productivity(run, first, end), first)
    culture = run.formed("threonine", start, end) / volume_time[end]
    put("productivity_c", "g/(L*h)", "Threonine formed per integral of V. " + WITHDRAWALS, culture)
    # The sampling-plan share includes all analytical samples through the final harvest assay.
    sample_share = sum(v for t, v in run.samples.items() if start <= t <= end) / run.volume(end)
    put("sample_share", "L/L", "Sample volume, final Broth mass and Density.", sample_share)
    record_yields(run, start, feed, production, end, put)

    carbon_inputs = "DCW, Threonine, Acetate, Xylose, GLC3B, Feed pump total"
    closure_inputs = {
        "carbon": carbon_inputs + " and net CO2.",
        "nitrogen": "DCW, Threonine, NH3B and Base pump total times base density and NH3 fraction.",
        "electrons": carbon_inputs + " and net O2.",
    }
    # Quantified opening glucose fixes the denominator. Later glucose terms increase recovery.
    if start in run.limits:
        raise ValueError("Closure requires quantified opening glucose")
    scenarios = (run.conc["glucose"], run.glucose_at_limits(run.limits))
    for element, inputs in closure_inputs.items():
        name = element.removesuffix("s") + "_closure"
        low, high = (
            [closure(run, element, start, t, gas_totals, g) for t in hours] for g in scenarios
        )
        note = f"{inputs} Case formulas and strengths. {WITHDRAWALS}"
        put(name, "mol/mol", note, bounds(low[-1], high[-1]))
        put(
            name + "_curve",
            "mol/mol",
            "From opening to each draw. " + note,
            bounds(low, high),
            times=hours,
        )
    mass_inputs = "Feed/Base pump totals and densities, evaporation, gas exchange. " + WITHDRAWALS
    ratio = mass_closure(run, start, end, o2, co2)
    put("mass_closure", "g/g", mass_inputs, ratio)

    gas = "Air flow, O2 out, CO2 out and dry inlet fractions."
    for name, rates in (("our", our), ("cer", cer)):
        put(name, "mol/h", gas, [rates[t] for t in knots], times=knots)
    # At a knot the molar respiratory quotient is the instantaneous CER/OUR.
    put("rq", "mol/mol", "CER / OUR. " + gas, [cer[t] / our[t] for t in knots], times=knots)
    put("cumulative_o2", "mol", "Integrated OUR. " + gas, o2)
    put("cumulative_co2", "mol", "Integrated CER. " + gas, co2)
    mu, qp, qs = specific_rates(run, start, feed, production, end, biomass_time)
    put("mu", "1/h", "DCW, Broth mass, Density and Sample volume.", mu, start, feed)
    for name, rate, substrate in (
        ("qp", qp, "Threonine"),
        ("qs", qs, "GLC3B, Feed pump total and glucose strength"),
    ):
        put(
            name,
            "g/(g DCW*h)",
            f"{substrate} and integrated DCW * V. {WITHDRAWALS}",
            rate,
            production,
        )
    titer = run.conc["threonine"](end)
    put("harvest_titer", "g/L", "Samples Threonine at the final harvest Draw time.", titer, end)
    for name in ("feed", "base"):
        stream = run.streams[name]
        bottle = run.signal(stream["check_only"] + " (g)")
        loss = bottle(start) - bottle(end)
        # Relative delivery error uses the independent bottle loss as the reference.
        error = run.pumped_mass(name, start, end) / loss - 1
        note = f"{stream['primary']} times density minus {stream['check_only']} loss, divided by bottle loss."
        put(name + "_delivery_agreement", "g/g", note, error)
    return output


def write_results(path, entries):
    with path.open("w", encoding="utf-8", newline="\n") as out:
        for i, (name, entry) in enumerate(entries.items()):
            if i:
                print(file=out)
            print(f"[results.{name}]", file=out)
            for key, value in entry.items():
                print(f"{key} = {json.dumps(value, default=float)}", file=out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("case", "files", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    with args.case.open("rb") as file:
        case = tomllib.load(file, parse_float=Fraction)
    write_results(args.out, results(Run(case, args.files), case))


if __name__ == "__main__":
    main()
