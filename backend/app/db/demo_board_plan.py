"""Plan the demo workspace's artifacts and boards from its live studies.

Everything is resolved by name and role from what the API reports, never from a generated
sidecar, so the same rule plans the same content after a rebuild of the corpus.

Only live studies with bound runs and a scalar response are considered. The lead overlay shows
one study: among those with six to twelve bound runs and at least two distinct treatments
(any such study when none varies), the one with the most runs, then the most treatments,
then the first name. Its metrics are the metrics of that study's responses, primary
first, as many as four and as the 48-series ceiling admits. A second overlay anchors the
same runs on an event they all record, else filters to a phase they all have. The review
table and the review template show the study with the most bound runs; the comparison
study is the runner-up for the lead.

The lead board is a document that opens with a finding read from the primary response of
the lead's treatment groups, the same groups its response table shows, and it is published
as the workspace's report.
"""

from typing import Any

from pydantic import JsonValue

from app.db.demo_board_finding import lead_finding
from app.db.study_api import StudyApi, active_scalar_responses

LEAD_RUN_BOUNDS = (6, 12)
SERIES_CEILING = 48
LEAD_METRICS = 4
ANCHOR_EVENTS = ("induction", "temperature_shift", "production_start", "feed_start")
BOOKEND_EVENTS = frozenset({"inoculation", "harvest"})
ALIGNED_PHASES = ("production", "feed")
REVIEW_TEMPLATE = "study-response-review:v4"
COMPARISON_TEMPLATE = "run-comparison:v2"
KPI_STATISTICS = (
    ("mean", "mean across runs"),
    ("maximum", "highest run"),
    ("minimum", "lowest run"),
)


def plan_workspace(api: StudyApi, lead_bounds: tuple[int, int] = LEAD_RUN_BOUNDS) -> dict[str, Any]:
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
    lead_metrics = _timeseries_response_metrics(lead, metrics)[
        : min(LEAD_METRICS, SERIES_CEILING // len(lead["run_ids"]))
    ]
    alignment = _alignment(api, lead["run_ids"])
    finding = lead_finding(api, lead)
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
    studies: list[dict[str, Any]], lead_bounds: tuple[int, int] = LEAD_RUN_BOUNDS
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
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
    """Return the board title shared by authoring and smoke checks."""
    return f"{study_name}: process review"


def _read_study(api: StudyApi, row: dict[str, Any]) -> dict[str, Any]:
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
    treatments: dict[str, list[tuple[str, str | None, str | None]]] = {
        unit["id"]: [] for unit in units
    }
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
        active_scalar_responses(api, path),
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
    }


def _most_runs(study: dict[str, Any]) -> tuple[int, str]:
    return (-len(study["run_ids"]), study["name"])


def _lead_candidates(
    studies: list[dict[str, Any]], bounds: tuple[int, int]
) -> list[dict[str, Any]]:
    sized = [study for study in studies if bounds[0] <= len(study["run_ids"]) <= bounds[1]]
    varied = [study for study in sized if study["treatments"] >= 2]
    return sorted(
        varied or sized,
        key=lambda study: (-len(study["run_ids"]), -study["treatments"], study["name"]),
    )


def _timeseries_response_metrics(
    study: dict[str, Any], metrics: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    chosen: list[dict[str, Any]] = []
    for response in study["responses"]:
        version = response["active_spec"]
        metric_id = version["metric_id"]
        if metric_id not in metrics:
            raise ValueError(
                f"Study {study['name']!r}: response {response['label']!r} names metric "
                f"{metric_id}, which is not in the active catalog"
            )
        if (
            version["spec"]["input"]["source_kind"] == "measurements"
            and metrics[metric_id] not in chosen
        ):
            chosen.append(metrics[metric_id])
    return chosen


def _alignment(api: StudyApi, run_ids: list[str]) -> dict[str, str] | None:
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


def _series_spec(
    title: str, run_ids: list[str], metrics: list[dict[str, Any]], **controls: str | bool
) -> dict[str, object]:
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


def _table_query(study: dict[str, Any], *, grouped: bool) -> dict[str, JsonValue]:
    query = {"kind": "table", "experiment_id": study["id"], "run_ids": study["run_ids"]}
    if grouped and study["condition_kind"] is not None:
        query |= {"group_by": "treatment", "condition_kind": study["condition_kind"]}
    return query


def _table_artifact(slug: str, study: dict[str, Any]) -> dict[str, object]:
    by = "treatment" if study["condition_kind"] is not None else "run"
    return {
        "slug": slug,
        "spec": {
            "kind": "response_table:v1",
            "title": f"{study['name']}: responses by {by}",
            "query": _table_query(study, grouped=True),
        },
    }


def _lead_artifacts(
    lead: dict[str, Any],
    metrics: list[dict[str, Any]],
    alignment: dict[str, str] | None,
    finding: str,
) -> list[dict[str, object]]:
    name, primary = lead["name"], lead["responses"][0]
    artifacts: list[dict[str, object]] = [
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
    for statistic, phrase in KPI_STATISTICS:
        by_treatment = statistic == "mean" and lead["condition_kind"] is not None
        label = "mean by treatment" if by_treatment else phrase
        artifacts.append(
            {
                "slug": f"kpi-{statistic}",
                "spec": {
                    "kind": "kpi:v1",
                    "title": f"{primary['label']}, {label}",
                    "query": _table_query(lead, grouped=False),
                    "response_id": primary["id"],
                    "statistic": statistic,
                    **({"by_treatment": True} if by_treatment else {}),
                },
            }
        )
    artifacts.append({"slug": "review-notes", "spec": _notes_spec(lead, alignment, finding)})
    return artifacts


def _alignment_phrase(alignment: dict[str, str]) -> str:
    if "event_anchor" in alignment:
        return f"from {alignment['event_anchor'].replace('_', ' ')}"
    return f"in the {alignment['phase_filter'].replace('_', ' ')} phase"


def _text(value: str) -> dict[str, str]:
    return {"type": "text", "value": value}


def _notes_spec(
    lead: dict[str, Any], alignment: dict[str, str] | None, finding: str
) -> dict[str, object]:
    primary = lead["responses"][0]
    grouping = (
        f"ordered by {', '.join(lead['factors'])}, block, and run"
        if lead["condition_kind"]
        else "one row per run"
    )
    checks = [
        [_text(f"Primary response: {primary['label']} ({primary['objective']}).")],
        [
            _text(
                "The mean indicator shows the eligible run count for each treatment."
                if lead["condition_kind"]
                else "Read the eligible count before quoting an indicator."
            )
        ],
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


def _lead_board(lead: dict[str, Any], alignment: dict[str, str] | None) -> dict[str, object]:
    def item(key: str, artifact: str) -> dict[str, object]:
        return {
            "item_key": key,
            "artifact": artifact,
            "layout": {"width": "full", "page_break_before": False},
        }

    items = [{**item("notes", "review-notes"), "cites": ["overlay", "responses"]}]
    items.append(item("overlay", "lead-overlay"))
    items += [item(f"kpi-{name}", f"kpi-{name}") for name, _ in KPI_STATISTICS]
    if alignment is not None:
        items.append(item("aligned", "aligned-overlay"))
    items.append(item("responses", "lead-responses"))
    return {
        "slug": "lead-review",
        "title": lead_board_title(lead["name"]),
        "publish": True,
        "items": items,
    }


def _template(
    api: StudyApi, slug: str, key: str, bindings: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    preview = api.request("POST", f"/api/templates/{key}/preview", body={"bindings": bindings})
    return {
        "slug": slug,
        "key": key,
        "bindings": bindings,
        "items": [
            {"item_key": item["item_key"], "kind": item["kind"]} for item in preview["items"]
        ],
    }


def _review_template(api: StudyApi, study: dict[str, Any]) -> dict[str, JsonValue]:
    primary = study["responses"][0]
    conditions = (
        f"The table shows {', '.join(study['factors'])} and orders runs by factor level and block. "
        if study["condition_kind"]
        else ""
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
                f"{conditions}"
                f"{primary['label']} is the primary response. The indicator is its mean "
                "over the runs with an eligible result."
            ),
        },
    )


def _comparison_template(
    api: StudyApi, study: dict[str, Any], metrics: dict[str, dict[str, Any]]
) -> dict[str, JsonValue]:
    metric = _timeseries_response_metrics(study, metrics)[0]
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
