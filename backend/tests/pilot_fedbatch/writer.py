"""Generate a constructed fed-batch run and its unrounded forward results."""

from __future__ import annotations

import argparse
import csv
import random
import tomllib
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from runpy import run_path

from tests.pilot_fedbatch.forward import (
    CASE,
    FIXTURE,
    Reading,
    floor_mass,
    forward,
    molar_mass,
    rate,
    to_minute,
    truth,
)

XLSX = Path(__file__).resolve().parents[2] / "scripts" / "synth_data" / "xlsx_writer.py"
CONTROLLER = (
    "Timestamp",
    "Vessel",
    "Broth mass (g)",
    "Feed pump total (mL)",
    "Feed bottle (g)",
    "Base pump total (mL)",
    "Base bottle (g)",
    "Air flow (mol/h)",
    "O2 out (%)",
    "CO2 out (%)",
    "DO (%)",
    "pH (pH)",
    "Temperature (C)",
    "Stirrer (rpm)",
    "OUR (mol/h)",
    "CER (mol/h)",
    "RQ (1)",
)
SAMPLED_VOLUME = "Sampled volume total (mL)"
OFFLINE = (
    "Sample code",
    "Draw time",
    "Analyzed at",
    "Sample volume (mL)",
    "Withdrawal kind",
    "Density (g/L)",
    "DCW (g/L)",
    "OD600 (AU)",
    "Threonine (g/L)",
    "Acetate (g/L)",
    "Xylose (g/L)",
)


def _rounded(value: float, instrument: str) -> float:
    step = Decimal(str(CASE["resolution"][instrument]))
    return float(step * round(Decimal(str(value)) / step))


def _decimal_comma(value: float, instrument: str) -> str:
    step = str(CASE["resolution"][instrument])
    places = len(step.partition(".")[2])
    return f"{_rounded(value, instrument):.{places}f}".replace(".", ",")


def write_controller(
    path: Path, readings: list[Reading], start: datetime, step_min: int, variant: dict
) -> None:
    rng = random.Random(CASE["seed"])
    feed, base = (CASE["streams"][key] for key in ("feed", "base"))
    gas = CASE["gas"]
    inlet, o2_in, co2_in = (
        gas[key] for key in ("inlet_mol_per_h", "inlet_o2_fraction", "inlet_co2_fraction")
    )
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";", lineterminator="\n")
        twice = variant.get("add_sample_total", False)
        writer.writerow([*CONTROLLER, SAMPLED_VOLUME] if twice else CONTROLLER)
        gap = variant.get("gap")
        for minute in range(0, len(readings), step_min):
            point = readings[minute]
            o2, co2 = rate(readings, minute)
            outlet = inlet - o2 + co2
            values = [
                (point.mass_g, "mass_g"),
                (point.feed_l * 1000, "pump_total_ml"),
                (feed["opening_bottle_g"] - point.feed_l * feed["density_g_per_l"], "mass_g"),
                (point.base_g * 1000 / base["density_g_per_l"], "pump_total_ml"),
                (base["opening_bottle_g"] - point.base_g, "mass_g"),
                (inlet, "air_mol_per_h"),
                (100 * (inlet * o2_in - o2) / outlet, "gas_percentage_points"),
                (100 * (inlet * co2_in + co2) / outlet, "gas_percentage_points"),
                (57 - 29 * o2 + rng.uniform(-0.4, 0.4), "do_percentage_points"),
                (6.83 + rng.uniform(-0.025, 0.025), "ph"),
                (33.4 + rng.uniform(-0.16, 0.16), "temperature_c"),
                (362 + 340 * o2 + rng.uniform(-4, 4), "stirrer_rpm"),
                (o2, "reported_rate_mol_per_h"),
                (co2, "reported_rate_mol_per_h"),
                (co2 / o2, "rq"),
            ]
            cells = [_decimal_comma(value, instrument) for value, instrument in values]
            if gap and to_minute(gap["start_hour"]) <= minute <= to_minute(gap["end_hour"]):
                cells[0] = gap["marker"]
            if twice:
                cells.append(_decimal_comma(point.sampled_l * 1000, "sample_volume_ml"))
            writer.writerow(
                [(start + timedelta(minutes=minute)).isoformat(), CASE["vessel"]["label"], *cells]
            )


def sample_code(minute: int) -> str:
    hours, minutes = divmod(minute, 60)
    suffix = f"m{minutes:02}" if minutes else ""
    return f"{CASE['vessel']['label']}-T{hours:02}{suffix}"


def _write_assays(directory: Path, readings: list[Reading], start: datetime) -> None:
    samples, resolution = CASE["samples"], CASE["resolution"]
    offline = CASE["files"]["offline"]
    rows = [OFFLINE]
    title = (
        "0",
        start.isoformat(),
        "#ARC-FILE#",
        "1.1a",
        start.date().isoformat(),
        (start + timedelta(hours=CASE["events"]["final_harvest"]["hour"])).date().isoformat(),
        "CEDEX BIO HT",
        "Pilot",
        "7.0.0.2410 (2410)",
        "Operator",
    )
    with (directory / CASE["files"]["cedex"]["name"]).open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        cedex = csv.writer(handle, delimiter="\t", lineterminator="\n")
        cedex.writerow(title)
        for minute in map(to_minute, samples["hours"]):
            point = readings[minute]
            code = sample_code(minute)
            draw = start + timedelta(minutes=minute)
            analyzed = draw + timedelta(minutes=samples["analysis_delay_min"])
            rows.append(
                (
                    code,
                    draw.isoformat(),
                    analyzed.isoformat(),
                    _rounded(samples["volume_ml"], "sample_volume_ml"),
                    samples["kind"],
                    _rounded(point.density_g_per_l, "density_g_per_l"),
                    _rounded(point.concentration("biomass"), "dcw_g_per_l"),
                    _rounded(
                        point.concentration("biomass") * CASE["model"]["od_per_biomass_g_per_l"],
                        "od",
                    ),
                    *(
                        _rounded(point.concentration(species), "hplc_g_per_l")
                        for species in ("threonine", "acetate", "xylose")
                    ),
                )
            )
            glucose = point.concentration("glucose")
            bound = resolution["glucose_quantification_g_per_l"]
            glucose_text = (
                f"< {bound:.2f}"
                if glucose < bound
                else f"{_rounded(glucose, 'cedex_glucose_g_per_l'):.2f}"
            )
            ammonia = _rounded(
                1000 * point.concentration("ammonia") / molar_mass("ammonia"), "cedex_ammonium_mm"
            )
            for test, unit, result in (
                ("GLC3B", "g/L", glucose_text),
                ("NH3B", "mM", f"{ammonia:.2f}"),
            ):
                cedex.writerow(
                    (
                        "40",
                        analyzed.isoformat(),
                        code,
                        CASE["vessel"]["label"],
                        "SAM",
                        "",
                        test,
                        "1/1",
                        unit,
                        "",
                        result,
                        "0",
                        "R",
                    )
                )
    # The enclosing corpus package imports app; the workbook serializer is standalone.
    xlsx = run_path(str(XLSX))
    end = start + timedelta(hours=CASE["events"]["final_harvest"]["hour"])
    harvest = [
        ("Vessel", "Harvest time", "Net floor scale (g)"),
        (CASE["vessel"]["label"], end.isoformat(), _rounded(floor_mass(readings[-1]), "mass_g")),
    ]
    (directory / offline["name"]).write_bytes(
        xlsx["workbook"](
            [
                xlsx["Worksheet"](offline["samples_sheet"], rows),
                xlsx["Worksheet"](offline["harvest_sheet"], harvest),
            ]
        )
    )


def _toml_value(value: float | list[float]) -> float | list[float]:
    return [round(item, 12) for item in value] if isinstance(value, list) else round(value, 12)


def write_case(
    directory: Path,
    variant: dict | None = None,
    *,
    feed_factor: float = 1.0,
    start: datetime | None = None,
    step_min: int | None = None,
) -> None:
    """Write the lab files and forward answers under one output directory."""
    start = CASE["start"] if start is None else start
    controller = CASE["files"]["controller"]
    step_min = controller["step_min"] if step_min is None else step_min
    readings = forward(feed_factor)
    files = directory / "files"
    files.mkdir(parents=True, exist_ok=True)
    write_controller(files / controller["name"], readings, start, step_min, variant or {})
    _write_assays(files, readings, start)
    results = truth(readings)
    (directory / "truth.toml").write_text(
        "[results]\n"
        + "".join(f"{name} = {_toml_value(value)!r}\n" for name, value in results.items()),
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--campaign", action="store_true")
    mode.add_argument(
        "--variant",
        choices=(
            "samples_counted_twice",
            "load_cell_gap",
            "load_cell_gap_status",
        ),
    )
    args = parser.parse_args()
    if args.campaign:
        campaign = CASE["campaign"]
        for index, run in enumerate(campaign["runs"]):
            write_case(
                args.directory / f"run-{index + 1:02}",
                feed_factor=run["feed_factor"],
                start=CASE["start"] + timedelta(hours=campaign["spacing_hours"] * index),
                step_min=campaign["controller_step_min"],
            )
    else:
        variant = (
            None
            if args.variant is None
            else tomllib.loads((FIXTURE / "variants" / f"{args.variant}.toml").read_text())
        )
        write_case(args.directory, variant)


if __name__ == "__main__":
    main()
