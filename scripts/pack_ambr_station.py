#!/usr/bin/env python3
"""Pack one ambr250 station's selected history members into an upload ZIP."""

from __future__ import annotations

import argparse
import os
import sys
import zipfile
from collections.abc import Sequence
from pathlib import Path

CATALOG_MEMBER = "VariableIdentifiers.txt"
EXPERIMENT_MEMBER = "ambr250 Experiment.txt"
HISTORY_SUFFIX = ".all.csv"
HISTORY_SIGNATURE = "PEGASUS_TIMESERIES_FILE_003"
HEADER_LINE_LIMIT = 4096
CORE_CHANNELS = (
    "pH (pH)",
    "Temperature (°C)",
    "DO (% air sat.)",
    "OUR (mmol/L/h)",
    "CER (mmol/L/h)",
    "Off-gas O₂% (%)",
    "Off-gas CO₂% (%)",
    "Stir speed (rpm)",
    "Air flow (mL/min)",
    "Total gas flow (mL/min)",
    "Volume - net water loss (mL)",
    "Base volume pumped (mL)",
    "Acid volume pumped (mL)",
    "Antifoam volume pumped (mL)",
    "Feed#1 volume pumped (mL)",
    "Feed#2 volume pumped (mL)",
    "Feed#3 volume pumped (mL)",
    "Feed#4 volume pumped (mL)",
)


def variable_key(path: Path) -> str | None:
    """Return the VariableKey on line 3 of a history file, or None for another framing."""
    with path.open("rb") as stream:
        head = [stream.readline(HEADER_LINE_LIMIT) for _ in range(3)]
    try:
        lines = [line.decode("utf-8-sig").rstrip("\r\n") for line in head]
    except UnicodeDecodeError:
        return None
    if lines[0] != HISTORY_SIGNATURE or not lines[1].startswith("ObjectKey,"):
        return None
    label, separator, key = lines[2].partition(",")
    if label != "VariableKey" or not separator or not key:
        return None
    return key


def select_members(station_dir: Path, channels: Sequence[str]) -> dict[str, list[Path]]:
    """Map each requested VariableKey to the history files in `station_dir` that carry it."""
    wanted = set(channels)
    selected: dict[str, list[Path]] = {key: [] for key in channels}
    for path in sorted(station_dir.iterdir()):
        if path.is_symlink() or not path.is_file() or not path.name.endswith(HISTORY_SUFFIX):
            continue
        key = variable_key(path)
        if key in wanted:
            selected[key].append(path)
    return selected


def write_package(
    output: Path,
    catalog: Path,
    experiment: Path,
    station_dir: Path,
    members: Sequence[Path],
) -> None:
    """Write the catalog, experiment file and history members as a deflated ZIP."""
    partial = output.with_name(output.name + ".partial")
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(catalog, CATALOG_MEMBER)
            archive.write(experiment, EXPERIMENT_MEMBER)
            for path in members:
                archive.write(path, f"{station_dir.name}/{path.name}")
        os.replace(partial, output)
    finally:
        partial.unlink(missing_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    """Select history files by VariableKey and pack them with the catalog and experiment file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("station_dir", type=Path, help="directory of the station's *.all.csv files")
    parser.add_argument("catalog", type=Path, help="VariableIdentifiers.txt")
    parser.add_argument("experiment", type=Path, help="ambr250 Experiment.txt")
    parser.add_argument("output", type=Path, help="ZIP to write")
    parser.add_argument(
        "--channels",
        nargs="+",
        metavar="KEY",
        help="VariableKeys to pack (default: the 18 core channels that are present)",
    )
    args = parser.parse_args(argv)

    channels = tuple(dict.fromkeys(args.channels or CORE_CHANNELS))
    selected = select_members(args.station_dir, channels)
    missing = [key for key, paths in selected.items() if not paths]
    for key in missing:
        print(f"not found in {args.station_dir}: {key}", file=sys.stderr)
    if args.channels and missing:
        print("nothing written: a requested VariableKey has no history file", file=sys.stderr)
        return 1
    members = [path for paths in selected.values() for path in paths]
    if not members:
        print("nothing written: no requested VariableKey has a history file", file=sys.stderr)
        return 1

    write_package(args.output, args.catalog, args.experiment, args.station_dir, members)
    for key, paths in selected.items():
        for path in paths:
            print(f"{key}\t{args.station_dir.name}/{path.name}")
    print(
        f"wrote {args.output}: {len(members) + 2} members, "
        f"{len(members)} history, {args.output.stat().st_size} bytes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
