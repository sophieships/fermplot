"""Small synthetic tanks and sample-window keys used only by the proving ground."""

from math import isclose, log
from random import Random
from statistics import fmean

from scripts.synth_data.run_table import split_unit
from tests.proving_ground.generate import Answer, Run
from tests.proving_ground.manifest import Operand

TIME = "Time (h)"
DCW = "Dry Cell Weight (g/L)"
SUGAR = "Glucose (g/L)"
LYS = "L-lysine (g/L)"


def check_balance(balance):
    if abs(balance["carbon_closure_fraction"]) > 1e-5 or abs(balance["volume_closure_l"]) > 1e-5:
        raise ValueError("Carbon or liquid inventory drift")
    # Only carbon-bearing species have a full material ledger here. The yeast
    # model tracks assimilable N by growth demand without sampling losses.
    for name in (
        balance["element_closure"]["carbon"]["pools"].keys() & balance["species_ledger"].keys()
    ):
        pool = balance["species_ledger"][name]
        supplied = pool["initial_g"] + pool["delivered_g"] + pool["formed_g"]
        spent = pool["final_g"] + pool["consumed_g"] + pool["withdrawn_g"]
        if not isclose(supplied, spent, abs_tol=1e-6, rel_tol=1e-7):
            raise ValueError(f"Unbalanced species: {name}")


def simulate_tank(lab, scale, seed):
    """Use a fixed conversion yield, with glucose as the only carbon feed.

    Batch uptake tapers with residual sugar. Chemostat growth follows Monod
    kinetics with matched inlet/outlet flows and samples from the effluent.
    The toy carbon ledger assumes 48% C in cells, free base lysine and all
    remaining carbon respired. No evaporation or net titrant volume.
    """
    continuous = lab.model == "chemostat"
    lysine = lab.model == "corynebacterium"
    rng = Random(seed)
    volume = 0.65 * scale
    sugar_in = 10 if continuous else 70 if lysine else 28
    yx = 0.48 if continuous else 0.19 if lysine else 0.38
    yp = rng.uniform(0.38, 0.42) if lysine else 0
    mu = rng.uniform(0.38, 0.42) if continuous else 0.24 if lysine else 0.105
    sugar = 0.1 * 0.1 / (mu - 0.1) if continuous else sugar_in
    cells = yx * (sugar_in - sugar) if continuous else rng.uniform(0.25, 0.35)
    product = 0
    co2_c = 0
    incoming = volume * (0.4 * sugar + 0.48 * cells)
    removed = 0
    events = [(0, "Steady at D = 0.10/h" if continuous else "Inoculation")]
    rows, samples = [], []
    for step in range(round(lab.duration_h * 4) + 1):
        hour = step / 4
        dilution = (0.10 if hour < 48 else 0.22) if continuous else 0
        if continuous and hour == 48:
            events.append((hour, "Step to D = 0.22/h"))
        carbon = 0.4 * sugar + 0.48 * cells + (72 / 146) * product
        if not isclose(volume * carbon + removed + co2_c, incoming, abs_tol=1e-7):
            raise ValueError("Unbalanced tank carbon")
        if not (0 < volume <= scale and 0 <= sugar <= sugar_in and 0 < cells < 30):
            raise ValueError("Tank outside physical range")
        row = {
            TIME: hour,
            DCW: cells,
            SUGAR: sugar,
            "Vessel Volume (L)": volume,
            "CO2 carbon (g)": co2_c,
            "Carbon out in broth (g)": removed,
            "Carbon in (g)": incoming,
        }
        if continuous:
            row.update({"D (1/h)": dilution, "Flow (L/h)": dilution * volume})
        elif lysine:
            row.update({LYS: product, "pH": 7.1 - 0.05 * cells / 14, "DO (%)": 85 - 4 * cells})
        else:
            # Fixed shear rate. Biomass-dependent thickening inspired by PMC6963652.
            row.update(
                {
                    "Viscosity (mPa.s)": 1 + 0.55 * cells**2,
                    "DO (%)": 92 - 7 * cells,
                    "Torque (N.m)": 0.015 + cells**2 * 0.0005,
                }
            )
        rows.append(row)
        if step % 16 == 0 or hour == lab.duration_h:
            samples.append(row)
            if not continuous and hour != lab.duration_h:
                removed += 0.005 * carbon
                volume -= 0.005
        if hour == lab.duration_h:
            break
        # A reporting interval exceeds the relaxation time of residual sugar.
        for _ in range(10):
            rate = mu * (sugar / (0.1 + sugar) if continuous else sugar / sugar_in)
            used = 0.025 * rate * cells / yx
            exchange = 0.025 * dilution
            incoming += volume * exchange * 0.4 * sugar_in
            removed += volume * exchange * (0.4 * sugar + 0.48 * cells)
            co2_c += volume * used * (0.4 - 0.48 * yx - (72 / 146) * yp)
            sugar += exchange * (sugar_in - sugar) - used
            cells += yx * used - exchange * cells
            product += yp * used
    events.append((lab.duration_h, "End of collection" if continuous else "Harvest"))
    return Run(rows, samples, events)


def sample_answer(target, vessel, samples, readings):
    """Compute from unrounded draws and independently check observability at file precision."""
    start, end = target.window_h
    draws = [s for s in samples if start <= s[TIME] <= end]
    if not draws:
        raise ValueError("No draws in answer window")

    def calculate(rows):
        first, last = rows[0], rows[-1]
        metric = target.inputs[0]
        if target.method == "mean":
            return fmean(row[metric] for row in rows)
        if target.method == "peak":
            return max(row[metric] for row in rows)
        if first[TIME] != start or last[TIME] != end:
            raise ValueError("Missing endpoint draw")
        if target.method == "log_slope":
            return log(last[metric] / first[metric]) / (end - start)
        change = last[metric] - first[metric]
        if target.method == "productivity":
            return change / (end - start)
        substrate = target.inputs[1]
        return change / (first[substrate] - last[substrate])

    observed = {
        (p.time, p.metric, p.unit): p.value
        for points in readings.values()
        for p in points
        if p.vessel == vessel
    }
    rounded = [
        {TIME: s[TIME], **{c: observed[s[TIME], *split_unit(c)] for c in target.inputs}}
        for s in draws
    ]
    value = calculate(draws)
    if abs(value - calculate(rounded)) > target.tolerance:
        raise ValueError(f"Tolerance below file precision for {target.metric}")
    calculation = {
        "mean": "Arithmetic mean of the sampled concentrations",
        "peak": "Maximum sampled value",
        "log_slope": "Natural log of final over initial OD divided by elapsed hours",
        "productivity": "Final minus initial concentration divided by elapsed hours",
        "yield": "Ethanol gain divided by glucose consumed",
    }[target.method]
    rows = draws if target.method in {"mean", "peak"} else [draws[0], draws[-1]]
    return Answer(
        **target.model_dump(exclude={"window_h", "inputs", "method"}),
        vessel=vessel,
        value=value,
        time=end,
        calculation=calculation,
        inputs=[
            Operand(vessel=vessel, metric=split_unit(column)[0], time=row[TIME])
            for column in target.inputs
            for row in rows
        ],
    )
