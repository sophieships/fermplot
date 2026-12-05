"""Plan the demo workspace's artifacts and boards from its live studies.

Everything is resolved by name and role from what the API reports, never from a generated
sidecar, so the same rule plans the same content after a rebuild of the corpus.

Only live studies with bound runs and a response are considered. The lead overlay shows
one study: among those with six to twelve bound runs and at least two distinct treatments
(any such study when none varies), the one with the most runs, then the most treatments,
then the first name. Its metrics are the metrics of that study's responses, primary
first, as many as four and as the 48-series ceiling admits. A second overlay anchors the
same runs on an event they all record, else filters to a phase they all have. The review
table and the review template show the study with the most bound runs; the comparison
study is the runner-up for the lead. A blocked study never leads: a KPI reads one block,
and the lead's KPIs name none. The review template gives a blocked study one indicator
per block.

The lead board is a document that opens with a finding read from the primary response of
the lead's treatment groups, the same groups its response table shows, and it is published
as the workspace's report.
"""

from math import floor, log10
from urllib.parse import urlencode

from app.db.study_api import StudyApi

LEAD_RUN_BOUNDS = (6, 12)
SERIES_CEILING = 48
LEAD_METRICS = 4
ANCHOR_EVENTS = ("induction", "temperature_shift", "production_start", "feed_start")
BOOKEND_EVENTS = frozenset({"inoculation", "harvest"})
ALIGNED_PHASES = ("production", "feed")
REVIEW_TEMPLATE = "study-response-review:v2"
COMPARISON_TEMPLATE = "run-comparison:v1"
KPI_STATISTICS = (
    ("mean", "mean across runs"),
    ("maximum", "highest run"),
    ("minimum", "lowest run"),
)


def plan_workspace(api: StudyApi, lead_bounds: tuple[int, int] = LEAD_RUN_BOUNDS) -> dict:
    """Read the workspace and return the artifacts, templates and boards to author.

    Raises:
        ValueError: If no study has a run count inside ``lead_bounds`` or a study's
            response names a metric outside the active catalogue.
    """
    metrics = {row["id"]: row for row in api.page("/api/metrics?include_inactive=false", "metrics")}
    studies = [
        study
        for row in api.page("/api/experiments", "experiments")
        if row["status"] != "archived"
        for study in [_read_study(api, row)]
        if study["run_ids"] and study["responses"]
    ]
    lead, review, comparison = select_board_studies(studies, lead_bounds)
    lead_metrics = _response_metrics(lead, metrics)[
        : min(LEAD_METRICS, SERIES_CEILING // len(lead["run_ids"]))
    ]
    alignment = _alignment(api, lead["run_ids"])
    finding = _finding(api, lead)
    artifacts = _lead_artifacts(lead, lead_metrics, alignment, finding)
    if review is not lead:
        artifacts.insert(-1, _table_artifact("review-responses", review))
    templates = [_review_template(api, review)]
    if comparison is not None:
        templates.append(_comparison_template(api, comparison, metrics))
    return {
        "lead": {
            "study": lead["name"],
            "experiment_id": lead["id"],
            "runs": len(lead["run_ids"]),
            "metrics": [metric["code"] for metric in lead_metrics],
            "alignment": alignment,
            "finding": finding,
        },
        "artifacts": artifacts,
        "templates": templates,
        "boards": [_lead_board(lead, alignment)],
    }


def select_board_studies(
    studies: list[dict], lead_bounds: tuple[int, int] = LEAD_RUN_BOUNDS
) -> tuple[dict, dict, dict | None]:
    """Select the lead, response review and optional comparison studies for the demo.

    Raises:
        ValueError: No study can supply the lead overlay.
    """
    candidates = _lead_candidates(studies, lead_bounds)
    if not candidates:
        raise ValueError(
            f"No study has {lead_bounds[0]} to {lead_bounds[1]} bound runs for the lead overlay"
        )
    comparison = candidates[1] if len(candidates) > 1 else None
    return candidates[0], min(studies, key=_most_runs), comparison


def lead_board_title(study_name: str) -> str:
    """Return the document board title shared by authoring and smoke checks."""
    return f"{study_name}: process review"


def _read_study(api: StudyApi, row: dict) -> dict:
    path = f"/api/experiments/{row['id']}"
    units = sorted(
        (
            unit
            for unit in api.page(path + "/design-units", "units")
            if unit["current_run_id"] is not None and unit["retired_at"] is None
        ),
        key=lambda unit: unit["position"],
    )
    bound = {unit["id"] for unit in units}
    conditions = [
        condition
        for condition in api.page(path + "/conditions", "assignments")
        if condition["unit_id"] in bound
    ]
    kinds = {condition["kind"] for condition in conditions}
    condition_kind = next((kind for kind in ("planned", "recorded") if kind in kinds), None)
    treatments: dict[str, list] = {unit["id"]: [] for unit in units}
    for condition in conditions:
        if condition["kind"] == condition_kind:
            treatments[condition["unit_id"]].append(
                (
                    condition["factor_id"],
                    condition["value_numeric"],
                    condition["value_categorical"],
                )
            )
    factors = sorted(
        (
            factor
            for factor in api.page(path + "/factors", "factors")
            if factor["retired_at"] is None
        ),
        key=lambda factor: factor["position"],
    )
    responses = sorted(
        (
            response
            for response in api.page(path + "/responses", "responses")
            if response["retired_at"] is None
        ),
        key=lambda response: (not response["is_primary"], response["position"]),
    )
    return {
        "id": row["id"],
        "name": row["name"],
        "run_ids": [unit["current_run_id"] for unit in units],
        "condition_kind": condition_kind,
        "treatments": len({tuple(sorted(values, key=repr)) for values in treatments.values()}),
        "factors": [factor["name"] for factor in factors],
        "responses": responses,
        "blocked": any(unit["block_label"] is not None for unit in units),
    }


def _most_runs(study: dict) -> tuple:
    return (-len(study["run_ids"]), study["name"])


def _lead_candidates(studies: list[dict], bounds: tuple[int, int]) -> list[dict]:
    sized = [
        study
        for study in studies
        if bounds[0] <= len(study["run_ids"]) <= bounds[1] and not study["blocked"]
    ]
    varied = [study for study in sized if study["treatments"] >= 2]
    return sorted(
        varied or sized,
        key=lambda study: (-len(study["run_ids"]), -study["treatments"], study["name"]),
    )


def _response_metrics(study: dict, metrics: dict[str, dict]) -> list[dict]:
    chosen: list[dict] = []
    for response in study["responses"]:
        metric_id = response["active_spec"]["metric_id"]
        if metric_id not in metrics:
            raise ValueError(
                f"Study {study['name']!r}: response {response['label']!r} names metric "
                f"{metric_id}, which is not in the active catalog"
            )
        if metrics[metric_id] not in chosen:
            chosen.append(metrics[metric_id])
    return chosen


def _alignment(api: StudyApi, run_ids: list[str]) -> dict | None:
    """Return the event every run can be anchored on, else a phase every run has."""
    events = [
        {
            event["event_type"]
            for event in api.request("GET", f"/api/runs/{run_id}/events")["events"]
            if event["event_ts_utc"] is not None
        }
        for run_id in run_ids
    ]
    shared = set.intersection(*events) - BOOKEND_EVENTS
    if shared:
        return {"event_anchor": _preferred(shared, ANCHOR_EVENTS)}
    phases = [
        {
            phase["phase_type"]
            for phase in api.request("GET", f"/api/runs/{run_id}/phases")["phases"]
        }
        for run_id in run_ids
    ]
    shared = set.intersection(*phases)
    if shared:
        return {"phase_filter": _preferred(shared, ALIGNED_PHASES)}
    return None


def _preferred(found: set[str], preference: tuple[str, ...]) -> str:
    return next((name for name in preference if name in found), min(found))


def _series_spec(title: str, run_ids: list[str], metrics: list[dict], **controls) -> dict:
    return {
        "kind": "timeseries:v1",
        "title": title,
        "query": {
            "kind": "series",
            "series_representation": "acquisition-v1",
            "run_ids": run_ids,
            "metric_ids": [metric["id"] for metric in metrics],
            **controls,
        },
    }


def _table_query(study: dict, *, grouped: bool) -> dict:
    query = {"kind": "table", "experiment_id": study["id"], "run_ids": study["run_ids"]}
    if grouped and study["condition_kind"] is not None:
        query |= {"group_by": "treatment", "condition_kind": study["condition_kind"]}
    return query


def _table_artifact(slug: str, study: dict) -> dict:
    by = "treatment" if study["condition_kind"] is not None else "run"
    return {
        "slug": slug,
        "spec": {
            "kind": "response_table:v1",
            "title": f"{study['name']}: responses by {by}",
            "query": _table_query(study, grouped=True),
        },
    }


def _finding(api: StudyApi, study: dict) -> str:
    """State which treatment gave the best mean primary response, read as Table 1 groups it.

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
    suffix = f" {unit['symbol']}" if unit else ""
    symbols = (
        {entry["id"]: entry["symbol"] for entry in api.request("GET", "/api/units")}
        if any(
            item["unit_id"]
            for row in matrix["rows"]
            for item in (row["unit"] or {}).get("conditions", [])
        )
        else {}
    )
    labelled = []
    for group in matrix["treatment_groups"]:
        found = [values[run_id] for run_id in group["run_ids"] if run_id in values]
        if found:
            labelled.append(
                (sum(found) / len(found), len(found), _treatment_label(matrix, group, symbols))
            )
    label = primary["label"]
    if len(labelled) < 2:
        return (
            f"In this simulated study, the mean {label} was "
            f"{_figure(sum(values.values()) / len(values))}{suffix} over {_runs(len(values))}."
        )
    objective = primary["objective"]
    if objective == "target":
        target = float(primary["target_value"])
        labelled.sort(key=lambda entry: (abs(entry[0] - target), entry[2]))
        (best, best_n, best_label), (other, other_n, other_label) = labelled[:2]
        return (
            f"In this simulated study, {best_label} came closest to the "
            f"{_figure(target)}{suffix} target for {label}: a mean of {_figure(best)}{suffix} "
            f"over {_runs(best_n)}, against {_figure(other)}{suffix} over {_runs(other_n)} "
            f"for {other_label}."
        )
    lowest = objective == "minimize"
    labelled.sort(key=lambda entry: (entry[0] if lowest else -entry[0], entry[2]))
    (best, best_n, best_label), (other, other_n, other_label) = labelled[:2]
    return (
        f"In this simulated study, {best_label} gave the {'lowest' if lowest else 'highest'} "
        f"mean {label}: {_figure(best)}{suffix} over {_runs(best_n)}, "
        f"{_figure(abs(best - other))}{suffix} {'below' if lowest else 'above'} {other_label} "
        f"({_figure(other)}{suffix} over {_runs(other_n)})."
    )


def _treatment_label(matrix: dict, group: dict, symbols: dict[str, str]) -> str:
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


def _lead_artifacts(
    lead: dict, metrics: list[dict], alignment: dict | None, finding: str
) -> list[dict]:
    name, primary = lead["name"], lead["responses"][0]
    artifacts = [
        {
            "slug": "lead-overlay",
            "spec": _series_spec(
                f"{name}: {', '.join(metric['display_name'] for metric in metrics)}",
                lead["run_ids"],
                metrics,
            ),
        }
    ]
    if alignment is not None:
        artifacts.append(
            {
                "slug": "aligned-overlay",
                "spec": _series_spec(
                    f"{name}: {metrics[0]['display_name']} {_alignment_phrase(alignment)}",
                    lead["run_ids"],
                    metrics[:1],
                    **alignment,
                    **(
                        {"include_events": True}
                        if "event_anchor" in alignment
                        else {"include_phases": True}
                    ),
                ),
            }
        )
    artifacts.append(_table_artifact("lead-responses", lead))
    artifacts += [
        {
            "slug": f"kpi-{statistic}",
            "spec": {
                "kind": "kpi:v1",
                "title": f"{primary['label']}, {phrase}",
                "query": _table_query(lead, grouped=False),
                "response_id": primary["id"],
                "statistic": statistic,
            },
        }
        for statistic, phrase in KPI_STATISTICS
    ]
    artifacts.append({"slug": "review-notes", "spec": _notes_spec(lead, alignment, finding)})
    return artifacts


def _alignment_phrase(alignment: dict) -> str:
    if "event_anchor" in alignment:
        return f"from {alignment['event_anchor'].replace('_', ' ')}"
    return f"in the {alignment['phase_filter'].replace('_', ' ')} phase"


def _text(value: str) -> dict:
    return {"type": "text", "value": value}


def _notes_spec(lead: dict, alignment: dict | None, finding: str) -> dict:
    primary = lead["responses"][0]
    grouping = (
        f"grouped by {', '.join(lead['factors'])}" if lead["condition_kind"] else "one row per run"
    )
    checks = [
        [_text(f"Primary response: {primary['label']} ({primary['objective']}).")],
        [_text("Read the eligible count on each indicator before quoting its value.")],
    ]
    if alignment is not None:
        checks.insert(
            1,
            [_text(f"The second chart shows the same runs {_alignment_phrase(alignment)}.")],
        )
    return {
        "kind": "markdown:v1",
        "title": f"{lead['name']}: review notes",
        "blocks": [
            {"type": "heading", "level": 2, "content": [_text("Finding")]},
            {
                "type": "paragraph",
                "content": [
                    _text(
                        f"{finding} The {len(lead['run_ids'])} runs are overlaid on elapsed "
                        "time in "
                    ),
                    {"type": "citation", "artifact": "lead-overlay", "label": "Figure 1"},
                    _text(f", and their retained responses, {grouping}, are in "),
                    {"type": "citation", "artifact": "lead-responses", "label": "Table 1"},
                    _text("."),
                ],
            },
            {"type": "list", "ordered": False, "items": checks},
        ],
    }


def _lead_board(lead: dict, alignment: dict | None) -> dict:
    def item(key: str, artifact: str, columns: int, rows: int) -> dict:
        return {
            "item_key": key,
            "artifact": artifact,
            "layout": {"column_span": columns, "row_span": rows},
        }

    items = [{**item("notes", "review-notes", 12, 1), "cites": ["overlay", "responses"]}]
    items.append(item("overlay", "lead-overlay", 8, 3))
    items += [item(f"kpi-{name}", f"kpi-{name}", 4, 1) for name, _ in KPI_STATISTICS]
    if alignment is not None:
        items.append(item("aligned", "aligned-overlay", 12, 2))
    items.append(item("responses", "lead-responses", 12, 2))
    return {
        "slug": "lead-review",
        "title": lead_board_title(lead["name"]),
        "mode": "document",
        "publish": True,
        "items": items,
    }


def _template(api: StudyApi, slug: str, key: str, bindings: dict) -> dict:
    preview = api.request("POST", f"/api/templates/{key}/preview", body={"bindings": bindings})
    return {
        "slug": slug,
        "key": key,
        "bindings": bindings,
        "items": [
            {"item_key": item["item_key"], "kind": item["kind"]} for item in preview["items"]
        ],
    }


def _review_template(api: StudyApi, study: dict) -> dict:
    primary = study["responses"][0]
    indicator = (
        "each indicator is its mean over one block's runs"
        if study["blocked"]
        else "the indicator is its mean over the runs"
    )
    return _template(
        api,
        "study-review",
        REVIEW_TEMPLATE,
        {
            "experiment_id": study["id"],
            "response_id": primary["id"],
            "title": f"{study['name']} review",
            "narrative": (
                f"Retained responses for the {len(study['run_ids'])} runs of {study['name']}. "
                f"{primary['label']} is the primary response; {indicator} with a retained "
                "result."
            ),
        },
    )


def _comparison_template(api: StudyApi, study: dict, metrics: dict[str, dict]) -> dict:
    metric = _response_metrics(study, metrics)[0]
    return _template(
        api,
        "run-comparison",
        COMPARISON_TEMPLATE,
        {
            "run_ids": study["run_ids"],
            "metric_id": metric["id"],
            "title": f"{study['name']}: {metric['display_name']} by run",
            "narrative": (
                f"{metric['display_name']} for the {len(study['run_ids'])} runs of "
                f"{study['name']}, on elapsed time from each run's start."
            ),
        },
    )
