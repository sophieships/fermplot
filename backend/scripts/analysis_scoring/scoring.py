"""Turn per-run results into scored rows, judge them against the tolerance file, print them.

A row is one quantity for one organism model, or for every model (``ALL``). A
relative-error row ranks its runs by ``|value − truth| / |truth|`` with every refused run
ranked above every measured error, and takes the nearest-rank median and p95: the
smallest error with at least half, or 95%, of the row's runs at or below it. A statistic
is judged only on a row with at least the tolerance file's minimum number of runs for it;
the row passes when every judged statistic is within its limit, so a refused run is never
within a limit. A bound row passes when it measured at least one run and no measured
value is above its ceiling.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from scripts.analysis_scoring.corpus import CorpusRun
from scripts.analysis_scoring.quantities import Measured, Quantity, Refused

ALL_MODELS = "ALL"
MEDIAN = Fraction(1, 2)
P95 = Fraction(95, 100)
_LIMIT_KEYS = frozenset({"median", "p95"})
MINIMUM_RUNS = "minimum_runs"


@dataclass(frozen=True, slots=True)
class Limits:
    """Largest relative error a row's median and p95 may reach."""

    median: float
    p95: float


@dataclass(frozen=True, slots=True)
class MinimumRuns:
    """Fewest runs a row needs for its median and its p95 to be judged."""

    median: int
    p95: int


@dataclass(frozen=True, slots=True)
class Tolerances:
    """Limits per quantity, the reviewed exceptions for one organism model, and row sizes."""

    limits: Mapping[str, Limits]
    overrides: Mapping[tuple[str, str], Limits]
    minimum_runs: MinimumRuns

    def for_row(self, quantity: str, model: str) -> Limits:
        """Return the override for this quantity and model, else the quantity's limits."""
        return self.overrides.get((quantity, model), self.limits[quantity])


def _object(value: object, allowed: Collection[str] | None, where: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object")
    unknown = [] if allowed is None else sorted(set(value) - set(allowed))
    if unknown:
        raise ValueError(f"{where}: unknown keys {', '.join(unknown)}")
    return value


def _limits(entry: Mapping[str, object], where: str) -> Limits:
    values = {}
    for key in ("median", "p95"):
        value = entry.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{where}: {key} must be a number, not {value!r}")
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{where}: {key} must be positive and finite, not {value!r}")
        values[key] = float(value)
    return Limits(**values)


def _minimum_runs(value: object) -> MinimumRuns:
    entry = _object(value, _LIMIT_KEYS, MINIMUM_RUNS)
    counts = {}
    for key in ("median", "p95"):
        count = entry.get(key)
        if isinstance(count, bool) or not isinstance(count, int) or count < 1:
            raise ValueError(
                f"{MINIMUM_RUNS}: {key} must be a positive whole number, not {count!r}"
            )
        counts[key] = count
    return MinimumRuns(**counts)


def parse_tolerances(document: object, quantities: Collection[str]) -> Tolerances:
    """Validate a tolerance document that names exactly the relative-error quantities.

    Raises:
        ValueError: ``minimum_runs`` or a quantity is missing or unknown, a limit is not a
            positive finite number, or an override has no ``reason``.
    """
    entries = dict(_object(document, {*quantities, MINIMUM_RUNS}, "tolerances"))
    if MINIMUM_RUNS not in entries:
        raise ValueError(f"tolerances: no {MINIMUM_RUNS}")
    minimum_runs = _minimum_runs(entries.pop(MINIMUM_RUNS))
    missing = sorted(set(quantities) - set(entries))
    if missing:
        raise ValueError(f"tolerances: no limits for {', '.join(missing)}")
    limits, overrides = {}, {}
    for quantity, value in entries.items():
        entry = _object(value, _LIMIT_KEYS | {"overrides"}, quantity)
        limits[quantity] = _limits(entry, quantity)
        models = _object(entry.get("overrides", {}), None, f"{quantity}.overrides")
        for model, override_value in models.items():
            where = f"{quantity}.overrides.{model}"
            override = _object(override_value, _LIMIT_KEYS | {"reason"}, where)
            reason = override.get("reason")
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError(f"{where}: an override needs a reason")
            overrides[(quantity, model)] = _limits(override, where)
    return Tolerances(limits, overrides, minimum_runs)


@dataclass(frozen=True, slots=True)
class RunResult:
    """What one quantity gave for one run."""

    quantity: str
    model: str
    run: str
    outcome: Measured | Refused


def score_runs(runs: Iterable[CorpusRun], quantities: Sequence[Quantity]) -> list[RunResult]:
    """Score every run for every quantity it has something to score for.

    A value that is not finite is counted as refused with the reason ``non_finite_value``.

    Raises:
        ValueError: a run's readings or truth cannot be scored, naming the run.
    """
    results = []
    for run in runs:
        for quantity in quantities:
            try:
                outcome = quantity.score(run)
            except ValueError as error:
                raise ValueError(f"{run.name}: {quantity.key}: {error}") from None
            if isinstance(outcome, Measured) and not math.isfinite(outcome.value):
                outcome = Refused("non_finite_value")
            if outcome is not None:
                results.append(RunResult(quantity.key, run.model_key, run.name, outcome))
    return results


@dataclass(frozen=True, slots=True)
class RowScore:
    """One quantity on one model's runs, or on every run (``ALL``).

    ``n`` counts every run in the row, ``refused`` those without a value. For a
    relative-error row the statistics are relative errors and ``median`` or ``p95`` is
    infinite when it ranks on a refusal; ``maximum`` is the largest measured error. For a
    bound row they are the measured values. Each is ``None`` when nothing was measured.
    ``judged`` names the statistics the row had enough runs to be held to; a row with
    none passes.
    """

    quantity: str
    model: str
    n: int
    refused: int
    median: float | None
    p95: float | None
    maximum: float | None
    limit: Limits | float
    judged: frozenset[str]
    passed: bool


def nearest_rank(ranked: Sequence[float], quantile: Fraction) -> float:
    """Return the smallest sorted value with at least ``quantile`` of the values at or below it."""
    return ranked[math.ceil(quantile * len(ranked)) - 1]


def relative_error(measured: Measured) -> float:
    """Return ``|value − truth| / |truth|``.

    Raises:
        ValueError: the truth is missing, zero or not finite.
    """
    truth = measured.truth
    if truth is None or truth == 0 or not math.isfinite(truth):
        raise ValueError(f"truth {truth!r} cannot scale a relative error")
    return abs(measured.value - truth) / abs(truth)


def _bound_row(
    quantity: Quantity, model: str, ceiling: float, results: Sequence[RunResult]
) -> RowScore:
    values = sorted(
        result.outcome.value for result in results if isinstance(result.outcome, Measured)
    )
    return RowScore(
        quantity=quantity.key,
        model=model,
        n=len(results),
        refused=len(results) - len(values),
        median=nearest_rank(values, MEDIAN) if values else None,
        p95=nearest_rank(values, P95) if values else None,
        maximum=values[-1] if values else None,
        limit=ceiling,
        judged=frozenset({"maximum"}),
        passed=bool(values) and values[-1] <= ceiling,
    )


def _error_row(
    quantity: Quantity,
    model: str,
    limits: Limits,
    minimum_runs: MinimumRuns,
    results: Sequence[RunResult],
) -> RowScore:
    errors = []
    for result in results:
        if isinstance(result.outcome, Measured):
            try:
                errors.append(relative_error(result.outcome))
            except ValueError as error:
                raise ValueError(f"{result.run}: {quantity.key}: {error}") from None
    errors.sort()
    refused = len(results) - len(errors)
    ranked = [*errors, *[math.inf] * refused]
    median, p95 = nearest_rank(ranked, MEDIAN), nearest_rank(ranked, P95)
    judged = frozenset(
        name
        for name, minimum in (("median", minimum_runs.median), ("p95", minimum_runs.p95))
        if len(ranked) >= minimum
    )
    return RowScore(
        quantity=quantity.key,
        model=model,
        n=len(results),
        refused=refused,
        median=median,
        p95=p95,
        maximum=errors[-1] if errors else None,
        limit=limits,
        judged=judged,
        passed=("median" not in judged or median <= limits.median)
        and ("p95" not in judged or p95 <= limits.p95),
    )


def score_rows(
    results: Iterable[RunResult], quantities: Sequence[Quantity], tolerances: Tolerances
) -> list[RowScore]:
    """Return each quantity's rows: one per model with a run in it, in name order, then ``ALL``.

    Raises:
        ValueError: a relative-error result has a truth that cannot scale an error.
    """
    by_row: dict[tuple[str, str], list[RunResult]] = defaultdict(list)
    for result in results:
        by_row[(result.quantity, result.model)].append(result)
        by_row[(result.quantity, ALL_MODELS)].append(result)
    rows = []
    for quantity in quantities:
        models = sorted(model for key, model in by_row if key == quantity.key)
        models = [model for model in models if model != ALL_MODELS]
        for model in [*models, ALL_MODELS] if models else []:
            row = by_row[(quantity.key, model)]
            if quantity.ceiling is None:
                limits = tolerances.for_row(quantity.key, model)
                rows.append(_error_row(quantity, model, limits, tolerances.minimum_runs, row))
            else:
                rows.append(_bound_row(quantity, model, quantity.ceiling, row))
    return rows


def exit_status(rows: Sequence[RowScore]) -> int:
    """Return 0 when every row passes and 1 when any row breaches."""
    return 0 if all(row.passed for row in rows) else 1


def _statistic(value: float | None, bound: bool) -> str:
    if value is None:
        return "-"
    if bound:
        return f"{value:.4f}"
    return "refused" if math.isinf(value) else f"{100 * value:.2f}%"


def _limit(row: RowScore) -> str:
    if isinstance(row.limit, Limits):
        return " / ".join(
            f"{100 * value:g}%" if name in row.judged else "-"
            for name, value in (("median", row.limit.median), ("p95", row.limit.p95))
        )
    return f"max <= {row.limit:.4f}"


def _result(row: RowScore) -> str:
    if not row.judged:
        return "too few runs"
    return "pass" if row.passed else "FAIL"


def render(rows: Sequence[RowScore], results: Sequence[RunResult]) -> str:
    """Return the row table, every refused run with its reason, and a one-line verdict."""
    header = ("quantity", "model", "n", "refused", "median", "p95", "max", "limit", "result")
    table = [header]
    for row in rows:
        bound = not isinstance(row.limit, Limits)
        table.append(
            (
                row.quantity,
                row.model,
                str(row.n),
                str(row.refused),
                _statistic(row.median, bound),
                _statistic(row.p95, bound),
                _statistic(row.maximum, bound),
                _limit(row),
                _result(row),
            )
        )
    widths = [max(len(line[column]) for line in table) for column in range(len(header))]
    left = {0, 1, 7, 8}
    lines = [
        "  ".join(
            cell.ljust(width) if column in left else cell.rjust(width)
            for column, (cell, width) in enumerate(zip(line, widths, strict=True))
        ).rstrip()
        for line in table
    ]
    refusals = [result for result in results if isinstance(result.outcome, Refused)]
    if refusals:
        lines += ["", "Refused runs:"]
        lines += [
            f"  {result.quantity}  {result.model}  {result.run}  {result.outcome.reason}"
            for result in sorted(refusals, key=lambda item: (item.quantity, item.model, item.run))
        ]
    judged = [row for row in rows if row.judged]
    breaches = sum(not row.passed for row in judged)
    verdict = (
        f"{breaches} of {len(judged)} judged rows breach"
        if breaches
        else f"all {len(judged)} judged rows pass"
    )
    if len(judged) < len(rows):
        verdict += f"; {len(rows) - len(judged)} rows have too few runs to judge"
    return "\n".join([*lines, "", verdict])
