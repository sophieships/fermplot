"""Write the demo lead board finding from its response matrix and Effects read."""

from math import exp, floor, isclose, log, log10
from typing import Any
from urllib.parse import urlencode

from app.db.study_api import StudyApi


def lead_finding(api: StudyApi, study: dict[str, Any]) -> str:
    """Describe the observed primary response for each factor assignment, across blocks.

    Raises:
        ValueError: If no run of the study has a current primary response value.
    """
    primary = study["responses"][0]
    query = [("run_ids", run_id) for run_id in study["run_ids"]]
    query += [("response_ids", primary["id"]), ("limit", 200)]
    if study["condition_kind"] is not None:
        query += [("group_by", "treatment"), ("condition_kind", study["condition_kind"])]
    matrix = api.request("GET", f"/api/experiments/{study['id']}/matrix?{urlencode(query)}")
    values, unit = {}, None
    for row in matrix["rows"]:
        cell = next(cell for cell in row["cells"] if cell["response_id"] == primary["id"])
        if cell["freshness"] == "current" and (cell["scalar"] or {}).get("value") is not None:
            values[row["id"]] = cell["scalar"]["value"]
            unit = (cell["evidence"] or {}).get("output_unit") or unit
    if not values:
        raise ValueError(f"Study {study['name']!r}: no run has a current {primary['label']!r}")
    suffix = f" {unit['symbol']}" if unit is not None else ""
    symbols = (
        {entry["id"]: entry["symbol"] for entry in api.request("GET", "/api/units")}
        if any(
            item["unit_id"]
            for row in matrix["rows"]
            for item in (row["unit"] or {}).get("conditions", [])
        )
        else {}
    )
    treatments: dict[str, list[str]] = {}
    for group in matrix["treatment_groups"]:
        run_ids = [run_id for run_id in group["run_ids"] if run_id in values]
        treatment = _treatment_label(matrix, group, symbols)
        if run_ids and treatment:
            treatments.setdefault(treatment, []).extend(run_ids)
    labelled = [
        (sum(values[run_id] for run_id in run_ids) / len(run_ids), treatment, run_ids)
        for treatment, run_ids in treatments.items()
    ]
    label = primary["label"]
    if len(labelled) < 2:
        return (
            f"In this simulated study, the mean {label} was "
            f"{_figure(sum(values.values()) / len(values))}{suffix} over {_runs(len(values))}."
        )
    objective = primary["objective"]
    if objective == "target":
        target = float(primary["target_value"])
        labelled.sort(key=lambda entry: (abs(entry[0] - target), entry[1]))
        (best, best_label, best_runs), (other, other_label, other_runs) = labelled[:2]
        return (
            f"In this simulated study, {best_label} came closest to the "
            f"{_figure(target)}{suffix} target for {label}: a mean of {_figure(best)}{suffix} "
            f"over {_runs(len(best_runs))}, against {_figure(other)}{suffix} "
            f"over {_runs(len(other_runs))} for {other_label}."
        )
    lowest = objective == "minimize"
    labelled.sort(key=lambda entry: (entry[0] if lowest else -entry[0], entry[1]))
    (best, best_label, best_runs), (other, other_label, other_runs) = labelled[:2]
    best_mean = f"{_figure(best)}{suffix} over {_runs(len(best_runs))}"
    other_mean = f"{_figure(other)}{suffix} over {_runs(len(other_runs))}"
    interval = _top_two_interval(api, study, primary["id"], values, best_runs, other_runs)
    if interval is None:
        return (
            f"In this simulated study, the observed mean {label} was {best_mean} for {best_label} "
            f"and {other_mean} for {other_label}."
        )
    finding = (
        f"In this simulated study, {best_label} had the {'lowest' if lowest else 'highest'} "
        f"observed mean {label}: {best_mean}, "
        f"{_figure(abs(best - other))}{suffix} {'below' if lowest else 'above'} {other_label} "
        f"({other_mean})."
    )
    low, high, log_scale, test_level = interval
    if low <= 0 <= high:
        bounds = (
            f"for the ratio of geometric means from {_figure(exp(low))} to {_figure(exp(high))}"
            if log_scale
            else f"from {_figure(low)} to {_figure(high)}{suffix}"
        )
        confidence_percent = 100 * (1 - test_level)
        finding += (
            f" The difference is not resolved by this experiment "
            f"({confidence_percent:g}% interval {bounds})."
        )
    return finding


def _top_two_interval(
    api: StudyApi,
    study: dict[str, Any],
    response_id: str,
    observed_values: dict[str, float],
    best_runs: list[str],
    other_runs: list[str],
) -> tuple[float, float, bool, float] | None:
    if study["condition_kind"] != "planned" or len(study["factors"]) != 1:
        return None
    path = f"/api/experiments/{study['id']}/effects?{urlencode({'response_ids': response_id})}"
    try:
        (response,) = api.request("GET", path)["responses"]
    except RuntimeError as exc:
        if str(exc).startswith((f"GET {path}: HTTP 409:", f"GET {path}: HTTP 413:")):
            return None
        raise
    fit = response["fit"]
    if fit is None or fit.get("kind") == "exploratory":
        return None
    if len({cell["units"] for cell in fit["cells"]}) != 1:
        return None
    if any(effect.get("adjustment") == "hsu" for effect in fit["effects"]):
        return None
    log_scale = fit["scale"] == "log"
    units = {}
    for unit in fit["units"]:
        # A grouped unit's fitted mean cannot verify its individual inputs.
        if len(unit["run_ids"]) != 1 or unit["value_count"] != 1:
            return None
        (run_id,) = unit["run_ids"]
        value = observed_values.get(run_id)
        if value is None or (log_scale and value <= 0):
            return None
        if log_scale:
            # The server's libm can round log one unit in the last place away from this one.
            if not isclose(log(value), unit["response"], rel_tol=1e-12, abs_tol=0):
                return None
        elif value != unit["response"]:
            return None
        units[run_id] = unit
    if units.keys() != observed_values.keys():
        return None
    levels = {point["unit_id"]: point["levels"][0] for point in fit["design_points"]}
    best = {levels[units[run_id]["unit_id"]] for run_id in best_runs}
    other = {levels[units[run_id]["unit_id"]] for run_id in other_runs}
    if len(best) != 1 or len(other) != 1:
        return None
    top, second = best.pop(), other.pop()
    transform = log if log_scale else float
    for effect in fit["effects"]:
        if effect["factor"] is None or effect["low"] is None or effect["high"] is None:
            continue
        pair = (effect["level"], effect["reference"])
        if pair == (top, second):
            return transform(effect["low"]), transform(effect["high"]), log_scale, fit["test_level"]
        if pair == (second, top):
            return (
                -transform(effect["high"]),
                -transform(effect["low"]),
                log_scale,
                fit["test_level"],
            )
    return None


def _treatment_label(matrix: dict[str, Any], group: dict[str, Any], symbols: dict[str, str]) -> str:
    row = next(row for row in matrix["rows"] if row["id"] == group["run_ids"][0])
    kind = matrix["selection"]["condition_kind"]
    order = {
        column["factor_version_id"]: index for index, column in enumerate(matrix["factor_columns"])
    }
    conditions = sorted(
        (item for item in row["unit"]["conditions"] if item["kind"] == kind),
        key=lambda item: order.get(item["factor_version_id"], len(order)),
    )
    return ", ".join(
        f"{item['factor_name']} {item['value_categorical']}"
        if item["value_numeric"] is None
        else f"{item['factor_name']} {item['value_numeric']}"
        + (f" {symbols[item['unit_id']]}" if item["unit_id"] else "")
        for item in conditions
    )


def _figure(value: float) -> str:
    """At least three significant figures, never in exponent form."""
    if value == 0:
        return "0"
    return f"{value:,.{max(0, 2 - floor(log10(abs(value))))}f}"


def _runs(count: int) -> str:
    return f"{count} run" if count == 1 else f"{count} runs"
