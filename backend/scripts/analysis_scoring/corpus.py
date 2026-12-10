"""Read a directory of generated runs: each ``*.csv`` beside the ``*.truth.json`` describing it."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TRUTH_SUFFIX = ".truth.json"


@dataclass(frozen=True, slots=True)
class Readings:
    """One column's non-empty cells, in file order, on its group's time column."""

    times_hours: tuple[float, ...]
    values: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class CorpusRun:
    """One generated run: its truth document and every column its truth places in a group."""

    name: str
    model_key: str
    truth: Mapping[str, Any]
    channels: Mapping[str, Readings]


def signature(run: CorpusRun, field: str) -> object:
    """Return the generator's signature value for one field."""
    return run.truth.get("signatures", {}).get(field)


def growth_truth(run: CorpusRun) -> float | None:
    """Return the generator's fitted concentration growth rate."""
    mu = signature(run, "mu_max_fit_1_per_h")
    return float(mu) if isinstance(mu, (int, float)) else None


def truth_window(run: CorpusRun) -> tuple[float, float, float] | None:
    """Return the fitted growth rate and the endpoints of its exponential window."""
    mu = growth_truth(run)
    window = signature(run, "exponential_window_h")
    if mu is None or not isinstance(window, list):
        return None
    start, end = window
    return mu, float(start), float(end)


def ledger_net_formed_g(run: CorpusRun, pool: str) -> float | None:
    """Return integrated net formation for a ledger pool recorded in grams."""
    amounts = run.truth.get("balance", {}).get("species_ledger", {}).get(pool, {})
    if "formed_g" not in amounts:
        return None
    return amounts["formed_g"] - amounts["consumed_g"]


def _number(cell: str, path: Path, column: str, line: int) -> float:
    try:
        return float(cell)
    except ValueError:
        message = f"{path.name} line {line}, column {column!r}: {cell!r} is not a number"
        raise ValueError(message) from None


def _channels(path: Path, series_groups: list[Mapping[str, Any]]) -> dict[str, Readings]:
    with path.open(newline="") as handle:
        rows = list(csv.reader(handle))
    header, body = rows[0], rows[1:]
    channels: dict[str, Readings] = {}
    for group in series_groups:
        time_column = group["time_column"]
        if time_column not in header:
            raise ValueError(f"{path.name}: time column {time_column!r} is not in the header")
        time_index = header.index(time_column)
        for metric in group["metrics"]:
            if metric not in header:
                continue
            index = header.index(metric)
            pairs = [
                (
                    _number(row[time_index], path, time_column, line),
                    _number(row[index], path, metric, line),
                )
                for line, row in enumerate(body, start=2)
                if row[index] != "" and row[time_index] != ""
            ]
            channels[metric] = Readings(
                tuple(time for time, _ in pairs), tuple(value for _, value in pairs)
            )
    return channels


def read_campaign(directory: Path) -> str | None:
    """Return the campaign shared by the manifest entries, if declared."""
    path = directory / "manifest.jsonl"
    campaigns: set[str | None] = set()
    try:
        with path.open() as handle:
            for number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                where = f"{path.name} line {number}"
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"{where}: {error}") from None
                if not isinstance(entry, dict):
                    raise ValueError(f"{where}: expected a manifest entry object")
                campaign = entry.get("campaign")
                if campaign is not None and (not isinstance(campaign, str) or not campaign.strip()):
                    raise ValueError(f"{where}: invalid campaign {campaign!r}")
                campaigns.add(campaign)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ValueError(f"{path.name}: {error}") from None
    if len(campaigns) > 1:
        raise ValueError(f"{path.name}: entries disagree on campaign")
    return next(iter(campaigns), None)


def read_corpus(directory: Path) -> list[CorpusRun]:
    """Return every run in ``directory``, ordered by file name.

    Raises:
        ValueError: the directory holds no runs, a CSV and its truth are not paired, a
            truth lacks its model or column groups, or a cell is not a number.
    """
    truths = {path.name.removesuffix(TRUTH_SUFFIX): path for path in directory.glob("*.truth.json")}
    tables = {path.stem: path for path in directory.glob("*.csv")}
    if not truths:
        raise ValueError(f"{directory} holds no *{TRUTH_SUFFIX} files")
    unpaired = sorted(truths.keys() ^ tables.keys())
    if unpaired:
        raise ValueError(f"{directory}: no CSV and truth pair for {', '.join(unpaired)}")
    runs = []
    for name in sorted(truths):
        try:
            truth = json.loads(truths[name].read_text())
            model_key, groups = truth["model_key"], truth["series_groups"]
        except json.JSONDecodeError as error:
            raise ValueError(f"{truths[name].name}: {error}") from None
        except (KeyError, TypeError) as error:
            raise ValueError(f"{truths[name].name}: no {error} in the truth") from None
        runs.append(CorpusRun(name, model_key, truth, _channels(tables[name], groups)))
    return runs
