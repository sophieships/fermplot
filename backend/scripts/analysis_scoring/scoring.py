"""Turn per-run results into scored rows, judge them against the tolerance file, print them.

A row is one quantity for one organism model, or for every model (``ALL``). A
relative-error row ranks its runs by ``|value − truth| / |truth|`` with every refused run
ranked above every measured error, and takes the nearest-rank median and p95: the
smallest error with at least half, or 95%, of the row's runs at or below it. A statistic
is judged only on a row with at least the tolerance file's minimum number of runs for it;
the row passes when every judged statistic is within its limit, so a refused run is never
within a limit. A bound row passes when it measured at least one run and no measured
value is above its ceiling. A coverage row counts the runs whose interval holds the truth;
its ``ALL`` row passes when they are at least the band's minimum share of all its runs and
at most its maximum share of the runs with an interval, judged on a row with the p95's
minimum number of runs.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from scripts.analysis_scoring.corpus import CorpusRun
from scripts.analysis_scoring.results import Interval, Measured, Quantity, Refused

ALL_MODELS = "ALL"
MEDIAN = Fraction(1, 2)
P95 = Fraction(95, 100)
_LIMIT_KEYS = frozenset({"median", "p95"})
_BAND_KEYS = ("minimum", "maximum")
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
class Band:
    """Least and greatest share of runs whose interval may hold the truth, both inclusive."""

    minimum: float
    maximum: float


@dataclass(frozen=True, slots=True)
class Tolerances:
    """Limits and bands per quantity, the reviewed exceptions for one model, and row sizes."""

    limits: Mapping[str, Limits]
    overrides: Mapping[tuple[str, str], Limits]
    minimum_runs: MinimumRuns
    bands: Mapping[str, Band]
    campaigns: Mapping[str, Mapping[tuple[str, str], Limits]]

    def for_row(self, quantity: str, model: str, *, campaign: str | None = None) -> Limits:
        """Return the limits for this row and corpus."""
        limits = self.campaigns.get(campaign) if campaign is not None else None
        if limits is not None and (limit := limits.get((quantity, model))) is not None:
            return limit
        return self.overrides.get((quantity, model), self.limits[quantity])


def _object(value: object, allowed: Collection[str] | None, where: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be an object")
    unknown = [] if allowed is None else sorted(set(value) - set(allowed))
    if unknown:
        raise ValueError(f"{where}: unknown keys {', '.join(unknown)}")
    return value


def _positive_limit(value: object, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{where} must be a number, not {value!r}")
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{where} must be positive and finite, not {value!r}")
    return float(value)


def _limits(entry: Mapping[str, object], where: str) -> Limits:
    return Limits(
        median=_positive_limit(entry.get("median"), f"{where}: median"),
        p95=_positive_limit(entry.get("p95"), f"{where}: p95"),
    )


def _model_limits(value: object, where: str) -> dict[str, Limits]:
    limits = {}
    for model, override_value in _object(value, None, where).items():
        path = f"{where}.{model}"
        override = _object(override_value, _LIMIT_KEYS | {"reason"}, path)
        reason = override.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"{path}: an override needs a reason")
        limits[model] = _limits(override, path)
    return limits


def _campaign_limits(
    value: object, quantities: Collection[str]
) -> dict[str, dict[tuple[str, str], Limits]]:
    campaigns = {}
    for campaign, overrides in _object(value, None, "campaigns").items():
        where = f"campaigns.{campaign}"
        campaigns[campaign] = {
            (quantity, model): limit
            for quantity, models in _object(overrides, quantities, where).items()
            for model, limit in _model_limits(models, f"{where}.{quantity}").items()
        }
    return campaigns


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


def _band(value: object, where: str) -> Band:
    entry = _object(value, _BAND_KEYS, where)
    bounds = {}
    for key in _BAND_KEYS:
        bound = entry.get(key)
        if isinstance(bound, bool) or not isinstance(bound, (int, float)):
            raise ValueError(f"{where}: {key} must be a number, not {bound!r}")
        if not 0 < bound <= 1:
            raise ValueError(f"{where}: {key} must be a share in (0, 1], not {bound!r}")
        bounds[key] = float(bound)
    band = Band(**bounds)
    if band.minimum > band.maximum:
        raise ValueError(f"{where}: minimum {band.minimum} is above maximum {band.maximum}")
    return band


def parse_tolerances(document: object, quantities: Collection[Quantity]) -> Tolerances:
    """Validate a tolerance document naming exactly the relative-error and coverage quantities.

    Raises:
        ValueError: ``minimum_runs`` or a quantity is missing or unknown, a limit is not a
            positive finite number, an override has no ``reason``, or a band is not two
            shares in (0, 1] with its minimum at or below its maximum.
    """
    errors = {q.key for q in quantities if q.ceiling is None and not q.coverage}
    coverage = sorted(q.key for q in quantities if q.coverage)
    entries = dict(_object(document, {*errors, *coverage, MINIMUM_RUNS, "campaigns"}, "tolerances"))
    if MINIMUM_RUNS not in entries:
        raise ValueError(f"tolerances: no {MINIMUM_RUNS}")
    minimum_runs = _minimum_runs(entries.pop(MINIMUM_RUNS))
    missing = sorted({*errors, *coverage} - set(entries))
    if missing:
        raise ValueError(f"tolerances: no limits for {', '.join(missing)}")
    bands = {key: _band(entries.pop(key), key) for key in coverage}
    campaigns = _campaign_limits(entries.pop("campaigns", {}), errors)
    limits, overrides = {}, {}
    for quantity, value in entries.items():
        entry = _object(value, _LIMIT_KEYS | {"overrides", "reason"}, quantity)
        reason = entry.get("reason")
        if "reason" in entry and (not isinstance(reason, str) or not reason.strip()):
            raise ValueError(f"{quantity}: reason must be nonempty text")
        limits[quantity] = _limits(entry, quantity)
        models = _model_limits(entry.get("overrides", {}), f"{quantity}.overrides")
        overrides.update({(quantity, model): limit for model, limit in models.items()})
    return Tolerances(limits, overrides, minimum_runs, bands, campaigns)


@dataclass(frozen=True, slots=True)
class RunResult:
    """What one quantity gave for one run."""

    quantity: str
    model: str
    run: str
    outcome: Measured | Interval | Refused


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


@dataclass(frozen=True, slots=True)
class CoverageRow:
    """Interval coverage on one model's runs, or on every run (``ALL``).

    ``n`` counts every run in the row, ``refused`` those without an interval and
    ``covered`` those whose interval holds the truth. Only the ``ALL`` row has a ``band``;
    ``judged`` is empty on a row without one or with too few runs, and such a row passes.
    """

    quantity: str
    model: str
    n: int
    refused: int
    covered: int
    band: Band | None
    judged: frozenset[str]
    passed: bool

    @property
    def coverage(self) -> float | None:
        """Share of the runs with an interval whose interval holds the truth."""
        intervals = self.n - self.refused
        return self.covered / intervals if intervals else None


Row = RowScore | CoverageRow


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


def _coverage_row(
    quantity: Quantity,
    model: str,
    band: Band | None,
    minimum_runs: MinimumRuns,
    results: Sequence[RunResult],
) -> CoverageRow:
    intervals = [result.outcome for result in results if isinstance(result.outcome, Interval)]
    covered = sum(interval.covers for interval in intervals)
    if band is None or len(results) < minimum_runs.p95:
        judged, passed = frozenset(), True
    else:
        judged = frozenset({"coverage"})
        passed = covered / len(results) >= band.minimum and covered / len(intervals) <= band.maximum
    return CoverageRow(
        quantity=quantity.key,
        model=model,
        n=len(results),
        refused=len(results) - len(intervals),
        covered=covered,
        band=band,
        judged=judged,
        passed=passed,
    )


def score_rows(
    results: Iterable[RunResult],
    quantities: Sequence[Quantity],
    tolerances: Tolerances,
    *,
    campaign: str | None = None,
) -> list[Row]:
    """Return each quantity's rows: one per model with a run in it, in name order, then ``ALL``.

    A coverage quantity's band applies to its ``ALL`` row only.

    Raises:
        ValueError: a relative-error result has a truth that cannot scale an error.
    """
    by_row: dict[tuple[str, str], list[RunResult]] = defaultdict(list)
    for result in results:
        by_row[(result.quantity, result.model)].append(result)
        by_row[(result.quantity, ALL_MODELS)].append(result)
    rows: list[Row] = []
    for quantity in quantities:
        models = sorted(model for key, model in by_row if key == quantity.key)
        models = [model for model in models if model != ALL_MODELS]
        for model in [*models, ALL_MODELS] if models else []:
            row = by_row[(quantity.key, model)]
            if quantity.coverage:
                band = tolerances.bands[quantity.key] if model == ALL_MODELS else None
                rows.append(_coverage_row(quantity, model, band, tolerances.minimum_runs, row))
            elif quantity.ceiling is None:
                limits = tolerances.for_row(quantity.key, model, campaign=campaign)
                rows.append(_error_row(quantity, model, limits, tolerances.minimum_runs, row))
            else:
                rows.append(_bound_row(quantity, model, quantity.ceiling, row))
    return rows


def exit_status(rows: Sequence[Row]) -> int:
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


def _judgeable(row: Row) -> bool:
    return not isinstance(row, CoverageRow) or row.band is not None


def _result(row: Row) -> str:
    if row.judged:
        return "pass" if row.passed else "FAIL"
    return "too few runs" if _judgeable(row) else "-"


def _statistics_line(row: RowScore) -> tuple[str, ...]:
    bound = not isinstance(row.limit, Limits)
    return (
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


def _coverage_line(row: CoverageRow) -> tuple[str, ...]:
    share, band = row.coverage, row.band
    return (
        row.quantity,
        row.model,
        str(row.n),
        str(row.refused),
        str(row.covered),
        "-" if share is None else f"{100 * share:.2f}%",
        f"{100 * band.minimum:g}% to {100 * band.maximum:g}%"
        if band is not None and row.judged
        else "-",
        _result(row),
    )


def _aligned(table: Sequence[tuple[str, ...]], left: Collection[int]) -> list[str]:
    widths = [max(len(line[column]) for line in table) for column in range(len(table[0]))]
    return [
        "  ".join(
            cell.ljust(width) if column in left else cell.rjust(width)
            for column, (cell, width) in enumerate(zip(line, widths, strict=True))
        ).rstrip()
        for line in table
    ]


def render(rows: Sequence[Row], results: Sequence[RunResult]) -> str:
    """Return the row tables, every refused run with its reason, and a one-line verdict."""
    statistics = [_statistics_line(row) for row in rows if isinstance(row, RowScore)]
    coverage = [_coverage_line(row) for row in rows if isinstance(row, CoverageRow)]
    header = ("quantity", "model", "n", "refused", "median", "p95", "max", "limit", "result")
    lines = _aligned([header, *statistics], {0, 1, 7, 8})
    if coverage:
        header = ("quantity", "model", "n", "refused", "covered", "coverage", "band", "result")
        lines += ["", *_aligned([header, *coverage], {0, 1, 6, 7})]
    refusals = sorted(
        [
            (result.quantity, result.model, result.run, outcome.reason)
            for result in results
            if isinstance(outcome := result.outcome, Refused)
        ],
        key=lambda refusal: refusal[:3],
    )
    if refusals:
        lines += ["", "Refused runs:"]
        lines += [
            f"  {quantity}  {model}  {run}  {reason}" for quantity, model, run, reason in refusals
        ]
    judged = [row for row in rows if row.judged]
    breaches = sum(not row.passed for row in judged)
    verdict = (
        f"{breaches} of {len(judged)} judged rows breach"
        if breaches
        else f"all {len(judged)} judged rows pass"
    )
    too_few = sum(not row.judged and _judgeable(row) for row in rows)
    if too_few:
        verdict += f"; {too_few} rows have too few runs to judge"
    return "\n".join([*lines, "", verdict])
