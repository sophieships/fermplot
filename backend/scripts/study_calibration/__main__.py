"""Measure the study effects model's interval coverage and false resolution on fresh campaigns.

Usage, from ``backend/``::

    uv run python -m scripts.study_calibration --campaigns 200 --truth-replicates 200 --out PATH

Each campaign index regenerates the alpha pilot ``ECOLI_INDUCTION_DOE`` twice at fresh
seeds, as defined (planted) and with its block made null (see ``design``), and fits every
model of each variant on titer and maximum acetate, raw and log. Truth replicates simulate
one run of every unit type, independently of the campaigns. Every record is appended to
``<out>.jsonl`` as it finishes; a rerun with the same base seed resumes from it, and the
result is recomputed from it alone, so the counts may grow between runs. Nothing else is
written: runs are simulated and evaluated in memory.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean
from typing import Any

from app.core.digests import ASCII_COMPACT_FINITE, ASCII_SPACED, canonical_bytes, canonical_digest
from app.services.effects.fit import INDEPENDENT_MODEL_VERSION
from app.services.scientific_methods import EVALUATOR_VERSION
from scripts.study_calibration.design import (
    DEFAULT_BASE_SEED,
    RESPONSES,
    SLOTS,
    Stream,
    UnitValues,
    Variant,
    campaign_runs,
    design_units,
    seed_base,
    simulate,
    truth_runs,
)
from scripts.study_calibration.estimands import KindStats, functionals, linear_truths
from scripts.study_calibration.known_null import known_null_counts
from scripts.study_calibration.tally import MODELS, SCALES, fit_campaign, tally
from scripts.synth_data.models import GENERATOR_REVISION, CampaignRun

REPOSITORY = Path(__file__).resolve().parents[3]
Record = dict[str, Any]


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPOSITORY, check=True, capture_output=True, text=True
    ).stdout.strip()


def _design() -> dict[str, Any]:
    return {
        variant.value: {
            "models": {model: list(factors) for model, factors in MODELS[variant].items()},
            "units": [
                {
                    "unit": unit.label,
                    "block": unit.block,
                    "levels": dict(unit.levels),
                    "type": unit.kind,
                    "normal": unit.normal,
                }
                for unit in design_units(variant)
            ],
        }
        for variant in Variant
    }


class Checkpoint:
    """The append-only record of finished draws; the first line pins what they mean."""

    def __init__(self, path: Path, header: Record) -> None:
        self.path = path
        self.records: dict[tuple[Any, ...], Record] = {}
        self.sizes: dict[tuple[Any, ...], int] = {}
        self.sessions: list[Record] = []
        self.skipped = 0
        if not path.exists():
            self._append(header)
            return
        lines = path.read_bytes().splitlines(keepends=True)
        if not lines or json.loads(lines[0]) != header:
            raise SystemExit(f"{path} was written for another base seed, design or version")
        for line in lines[1:]:
            try:
                record = json.loads(line)
            except ValueError:
                # Only a draw killed mid-write leaves a partial line; its draw reruns.
                self.skipped += 1
                continue
            if record["kind"] == "session":
                self.sessions.append(record)
                continue
            key = self.key(record)
            self.records.setdefault(key, record)
            self.sizes.setdefault(key, len(line))
        if not lines[-1].endswith(b"\n"):
            with path.open("ab") as stream:
                stream.write(b"\n")

    @staticmethod
    def key(record: Record) -> tuple[Any, ...]:
        """Identify a draw by its kind, variant and index."""
        return (record["kind"], record.get("variant"), record["index"])

    def _append(self, record: Record) -> int:
        line = canonical_bytes(record, ASCII_COMPACT_FINITE) + b"\n"
        with self.path.open("ab") as stream:
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())
        return len(line)

    def add(self, record: Record) -> int:
        """Append a finished draw, or a session line, and return the bytes written."""
        size = self._append(record)
        if record["kind"] == "session":
            self.sessions.append(record)
        else:
            self.records[self.key(record)] = record
            self.sizes[self.key(record)] = size
        return size


def _draw(
    kind: str,
    variant: Variant | None,
    index: int,
    labels: Sequence[str],
    runs: Sequence[CampaignRun],
    mapper: Callable[..., Iterable[UnitValues]],
) -> Record:
    load = os.getloadavg()
    started = time.perf_counter()
    results = list(mapper(simulate, runs))
    simulated = time.perf_counter()
    values = {label: result.values for label, result in zip(labels, results, strict=True)}
    record: Record = {
        "kind": kind,
        "variant": None if variant is None else variant.value,
        "index": index,
        "seeds": {label: run.seed for label, run in zip(labels, runs, strict=True)},
        "values": values,
        "reasons": {
            label: result.reasons
            for label, result in zip(labels, results, strict=True)
            if result.reasons
        },
    }
    fit_seconds = 0.0
    if variant is not None:
        record["fits"] = fit_campaign(variant, design_units(variant), values)
        fit_seconds = time.perf_counter() - simulated
    record["seconds"] = {
        "wall": time.perf_counter() - started,
        "simulate": math.fsum(result.simulate_seconds for result in results),
        "evaluate": math.fsum(result.evaluate_seconds for result in results),
        "fit": fit_seconds,
    }
    record["load"] = {"before": list(load), "after": list(os.getloadavg())}
    return record


def _progress(record: Record, total: int, size: int) -> None:
    seconds = record["seconds"]
    print(
        f"{record['kind']} {record['variant'] or ''} {record['index'] + 1}/{total} "
        f"wall {seconds['wall']:.1f}s simulate {seconds['simulate']:.1f}s "
        f"evaluate {seconds['evaluate']:.2f}s fit {seconds['fit']:.2f}s "
        f"load {record['load']['after'][0]:.2f} disk {size} B",
        flush=True,
    )


def _type_stats(
    truths: Sequence[Record], response: str, log: bool
) -> tuple[dict[str, KindStats | None], dict[str, int]]:
    values: dict[str, list[float]] = {}
    excluded: Counter[str] = Counter()
    for record in truths:
        for kind, by_response in record["values"].items():
            value = by_response[response]
            if value is None or (log and value <= 0):
                excluded[kind] += 1
                continue
            values.setdefault(kind, []).append(math.log(value) if log else value)
    kinds = set(values) | set(excluded)
    return {kind: KindStats.of(values.get(kind, [])) for kind in kinds}, dict(excluded)


def _results(campaigns: Sequence[Record], truths: Sequence[Record]) -> dict[str, Any]:
    stats = {
        (response.key, scale.value): _type_stats(truths, response.key, scale.value == "log")
        for response in RESPONSES
        for scale in SCALES
    }
    results: dict[str, Any] = {}
    for variant in Variant:
        units = design_units(variant)
        kinds = sorted({unit.kind for unit in units})
        mine = [record for record in campaigns if record["variant"] == variant.value]
        for model, factors in MODELS[variant].items():
            truth_functions = functionals(units, factors)
            for response in RESPONSES:
                for scale in SCALES:
                    kind_stats, _ = stats[(response.key, scale.value)]
                    truth = {
                        name: linear_truths(function, kinds, kind_stats)
                        for name, function in truth_functions.items()
                    }
                    summaries = [
                        record["fits"][model][response.key][scale.value] for record in mine
                    ]
                    results.setdefault(variant.value, {}).setdefault(model, {}).setdefault(
                        response.key, {}
                    )[scale.value] = tally(variant, summaries, truth)
    per_type: dict[str, Any] = {}
    for (response, scale), (kind_stats, excluded) in stats.items():
        for kind, summary in kind_stats.items():
            per_type.setdefault(kind, {}).setdefault(response, {})[scale] = {
                "runs": 0 if summary is None else summary.runs,
                "mean": None if summary is None else summary.mean,
                "sd": None if summary is None else math.sqrt(summary.variance),
                "excluded": excluded.get(kind, 0),
            }
    return {"results": results, "truth_per_type": per_type}


def _timing(records: Sequence[Record], sizes: Mapping[tuple[Any, ...], int]) -> dict[str, Any]:
    rows = [
        {
            "variant": record["variant"],
            "index": record["index"],
            "first_seed": min(record["seeds"].values()),
            **record["seconds"],
            "load_before": record["load"]["before"][0],
            "load_after": record["load"]["after"][0],
            "checkpoint_bytes": sizes[Checkpoint.key(record)],
        }
        for record in records
    ]
    return {
        "mean_wall_seconds": fmean(row["wall"] for row in rows) if rows else None,
        "draws": rows,
    }


def _failures(records: Iterable[Record]) -> dict[str, dict[str, int]]:
    counts: dict[str, Counter[str]] = {}
    for record in records:
        for reasons in record["reasons"].values():
            for response, reason in reasons.items():
                counts.setdefault(response, Counter())[reason] += 1
    return {response: dict(sorted(count.items())) for response, count in counts.items()}


def main(argv: Sequence[str] | None = None) -> int:
    """Run or resume the draws, then write the result recomputed from the checkpoint."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--known-null",
        action="store_true",
        help="calibrate pairwise and best-level comparison calls",
    )
    parser.add_argument("--campaigns", type=int, help="campaign indices per variant")
    parser.add_argument("--truth-replicates", type=int)
    parser.add_argument("--out", type=Path, help="result JSON path")
    parser.add_argument("--base-seed", type=int, default=DEFAULT_BASE_SEED)
    parser.add_argument("--workers", type=int, default=1, help="processes simulating units")
    args = parser.parse_args(argv)
    if args.known_null:
        print(canonical_bytes(known_null_counts(), ASCII_SPACED).decode())
        return 0
    if args.campaigns is None or args.truth_replicates is None or args.out is None:
        parser.error("pilot calibration requires --campaigns, --truth-replicates and --out")
    if args.campaigns < 0 or args.truth_replicates < 2 or args.workers < 1:
        parser.error("campaigns must be at least 0, truth replicates 2 and workers 1")
    largest = max(args.campaigns, args.truth_replicates) - 1
    seed_base(args.base_seed, largest, Stream.TRUTH)

    design = _design()
    header = {
        "kind": "header",
        "base_seed": args.base_seed,
        "generator_revision": GENERATOR_REVISION,
        "study_model_version": INDEPENDENT_MODEL_VERSION,
        "evaluator_version": EVALUATOR_VERSION,
        "design": canonical_digest(design, ASCII_COMPACT_FINITE),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = Checkpoint(args.out.with_suffix(".jsonl"), header)
    commit = _git("rev-parse", "HEAD")
    dirty = bool(_git("status", "--porcelain"))
    checkpoint.add(
        {
            "kind": "session",
            "commit": commit,
            "dirty": dirty,
            "argv": list(sys.argv[1:] if argv is None else argv),
            "started": datetime.now(UTC).isoformat(),
            "load": list(os.getloadavg()),
        }
    )

    pool = ProcessPoolExecutor(args.workers) if args.workers > 1 else None
    mapper: Callable[..., Iterable[UnitValues]] = pool.map if pool is not None else map
    try:
        for index in range(args.truth_replicates):
            if ("truth", None, index) in checkpoint.records:
                continue
            runs = truth_runs(args.base_seed, index)
            record = _draw("truth", None, index, list(runs), list(runs.values()), mapper)
            _progress(record, args.truth_replicates, checkpoint.add(record))
        for index in range(args.campaigns):
            for variant in Variant:
                if ("campaign", variant.value, index) in checkpoint.records:
                    continue
                labels = [unit.label for unit in design_units(variant)]
                runs = campaign_runs(variant, args.base_seed, index)
                record = _draw("campaign", variant, index, labels, runs, mapper)
                _progress(record, args.campaigns, checkpoint.add(record))
    finally:
        if pool is not None:
            pool.shutdown()

    truths = [checkpoint.records[("truth", None, index)] for index in range(args.truth_replicates)]
    campaigns = [
        checkpoint.records[("campaign", variant.value, index)]
        for index in range(args.campaigns)
        for variant in Variant
    ]
    result = {
        "instrument": {
            "commit": commit,
            "dirty": dirty,
            "argv": list(sys.argv[1:] if argv is None else argv),
            **{key: value for key, value in header.items() if key != "kind"},
            "campaigns": args.campaigns,
            "truth_replicates": args.truth_replicates,
            "sessions": checkpoint.sessions,
            "seed_rule": (
                f"seed = base_seed + (index * {len(Stream)} + stream) * {SLOTS} + slot; "
                f"stream {', '.join(f'{s.name.lower()}={s.value}' for s in Stream)}; "
                "slot = unit position 1-28 for a campaign, unit type 1-19 for truth"
            ),
            "checkpoint": str(checkpoint.path),
            "checkpoint_bytes": checkpoint.path.stat().st_size,
            "checkpoint_lines_skipped": checkpoint.skipped,
        },
        "design": design,
        **_results(campaigns, truths),
        "unit_value_failures": {
            "campaigns": _failures(campaigns),
            "truth_replicates": _failures(truths),
        },
        "timing": {
            "campaigns": {
                variant.value: _timing(
                    [record for record in campaigns if record["variant"] == variant.value],
                    checkpoint.sizes,
                )
                for variant in Variant
            },
            "truth_replicates": _timing(truths, checkpoint.sizes),
        },
    }
    args.out.write_bytes(canonical_bytes(result, ASCII_SPACED) + b"\n")
    print(f"wrote {args.out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
