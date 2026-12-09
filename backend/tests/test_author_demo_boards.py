"""Demo content planning rule, idempotent authoring and verification against a fake API."""

from math import inf, nextafter

import pytest

from app.db import author_demo_boards
from app.db.author_demo_boards import apply_plan, verify
from app.db.demo_board_plan import plan_workspace
from app.db.study_api import Journal
from app.services.effects.fit.result import Scale
from tests.demo_board_fixtures import FakeDemoApi, demo_study, demo_uuid

SETPOINT = demo_study(
    "FP-510 methanol setpoint optimization",
    12,
    levels=4,
    assay_codes=("methanol_conc",),
    responses=(
        ("Product at harvest", "product_concentration"),
        ("Max methanol", "methanol_conc"),
        ("Max DCW", "dry_cell_weight"),
        ("Last glucose", "glucose"),
        ("Max acetate", "acetate_conc"),
        ("Peak OUR", "our"),
    ),
)
FEED = demo_study("FP-310 bolus feed DoE", 11, levels=9)
INDUCTION = demo_study("FP-101 induction DoE", 28, levels=18)
CORPUS = (
    demo_study("FP-900 retired screen", 12, levels=6, status="archived"),
    demo_study("FP-810 golden batch", 12, kind=None),
    demo_study("FP-720 medium screen", 5, levels=5),
    INDUCTION,
    FEED,
    SETPOINT,
)


@pytest.fixture
def journal(tmp_path, monkeypatch):
    monkeypatch.setattr(author_demo_boards.time, "sleep", lambda seconds: None)
    return Journal(tmp_path / "journal.json", {"plan_digest": "d"})


def _slugs(plan):
    return [artifact["slug"] for artifact in plan["artifacts"]]


def _spec(plan, slug):
    return next(a["spec"] for a in plan["artifacts"] if a["slug"] == slug)


def test_the_lead_overlay_is_the_largest_varied_study_of_six_to_twelve_runs():
    plan = plan_workspace(FakeDemoApi(CORPUS))

    assert plan["lead"]["study"] == SETPOINT["name"]
    assert plan["lead"]["runs"] == 12
    assert plan["lead"]["metrics"] == [
        "product_concentration",
        "dry_cell_weight",
        "glucose",
        "acetate_conc",
    ]
    assert _slugs(plan)[0] == "lead-overlay"
    lead = _spec(plan, "lead-overlay")["query"]
    assert lead["run_ids"] == [demo_uuid(f"run:{SETPOINT['name']}:{i}") for i in range(12)]
    assert len(lead["metric_ids"]) == 4


def test_the_lead_board_uses_scalar_evidence_when_a_balance_is_primary(monkeypatch):
    api = FakeDemoApi(CORPUS)
    read_page = api.page

    def with_balance(path, key):
        rows = read_page(path, key)
        if path == f"/api/experiments/{demo_uuid(f'study:{SETPOINT["name"]}')}/responses":
            return [
                {
                    **rows[0],
                    "id": demo_uuid("balance"),
                    "label": "Net formation",
                    "position": 0,
                    "active_spec": {"metric_id": None, "spec": {"schema_version": 2}},
                },
                *rows,
            ]
        return rows

    monkeypatch.setattr(api, "page", with_balance)
    plan = plan_workspace(api)
    assert plan["lead"]["metrics"][0] == "product_concentration"
    assert "Product at harvest" in _paragraph(plan)[0]["value"]


def test_the_plan_covers_every_artifact_kind_and_three_boards():
    plan = plan_workspace(FakeDemoApi(CORPUS))

    assert _slugs(plan) == [
        "lead-overlay",
        "aligned-overlay",
        "lead-responses",
        "kpi-mean",
        "kpi-maximum",
        "kpi-minimum",
        "review-responses",
        "review-notes",
    ]
    aligned = _spec(plan, "aligned-overlay")["query"]
    assert aligned["event_anchor"] == "induction"
    assert len(aligned["metric_ids"]) == 1
    grouped = _spec(plan, "lead-responses")["query"]
    assert (grouped["group_by"], grouped["condition_kind"]) == ("treatment", "planned")
    assert _spec(plan, "kpi-mean")["by_treatment"] is True
    assert "group_by" not in _spec(plan, "kpi-mean")["query"]
    assert _spec(plan, "review-responses")["query"]["experiment_id"] == demo_uuid(
        f"study:{INDUCTION['name']}"
    )
    review, comparison = plan["templates"]
    assert review["key"] == "study-response-review:v4"
    assert review["bindings"]["experiment_id"] == demo_uuid(f"study:{INDUCTION['name']}")
    assert comparison["key"] == "run-comparison:v2"
    assert len(comparison["bindings"]["run_ids"]) == FEED["runs"]
    (board,) = plan["boards"]
    assert board["publish"] is True
    assert [(i["item_key"], i["layout"]["width"]) for i in board["items"]] == [
        ("notes", "full"),
        ("overlay", "full"),
        ("kpi-mean", "full"),
        ("kpi-maximum", "full"),
        ("kpi-minimum", "full"),
        ("aligned", "full"),
        ("responses", "full"),
    ]


def _paragraph(plan):
    blocks = _spec(plan, "review-notes")["blocks"]
    return next(block for block in blocks if block["type"] == "paragraph")["content"]


@pytest.mark.parametrize(
    ("test_level", "interval"),
    [(0.05, "95% interval from -0.323 to 0.723"), (0.10, "90% interval from -0.243 to 0.643")],
)
def test_the_lead_report_states_an_unresolved_difference_and_cites_its_evidence(
    test_level, interval
):
    values = (0.9, 1.4, 1.6, 0.9, 1.3, 1.8, 2.0, 1.3, 1.1, 1.6, 1.8, 1.1)
    lead = demo_study(
        "FP-510 methanol setpoint optimization",
        12,
        levels=4,
        values=values,
        objective="descriptive",
        test_level=test_level,
    )
    plan = plan_workspace(FakeDemoApi([lead, FEED]))

    finding = (
        "In this simulated study, Setpoint 2 g/L had the highest observed mean Titer at harvest: "
        "1.80 g/L over 3 runs, 0.200 g/L above Setpoint 1 g/L (1.60 g/L over 3 runs). "
        f"The difference is not resolved by this experiment ({interval} g/L)."
    )
    assert plan["lead"]["finding"] == finding
    content = _paragraph(plan)
    assert content[0]["value"].startswith(finding + " The 12 runs are overlaid")
    words = content[0]["value"].lower()
    assert "no difference" not in words and "no effect" not in words
    assert [
        (node["artifact"], node["label"]) for node in content if node["type"] == "citation"
    ] == [
        ("lead-overlay", "Figure 1"),
        ("lead-responses", "Table 1"),
    ]


def test_a_blocked_lead_compares_setpoints_across_blocks():
    # Run i has setpoint i % 4 in block i % 3 + 1. Setpoint means 1.00, 1.40, 1.90, 1.85;
    # the additive block fit leaves SSE 0.01875 on 6 df. The Tukey-Kramer half-width is
    # q(0.95; 4, 6) / sqrt(2) * sqrt(2 * 0.003125 / 3) = 3.4617 * 0.045644 = 0.1580.
    values = (1.0, 1.55, 1.75, 1.8, 1.05, 1.3, 1.95, 2.0, 0.95, 1.35, 2.0, 1.75)
    study = demo_study("Screen", 12, levels=4, blocks=3, values=values, objective="descriptive")

    assert plan_workspace(FakeDemoApi([study]))["lead"]["finding"] == (
        "In this simulated study, Setpoint 2 g/L had the highest observed mean Titer at harvest: "
        "1.90 g/L over 3 runs, 0.0500 g/L above Setpoint 3 g/L (1.85 g/L over 3 runs). "
        "The difference is not resolved by this experiment (95% interval from -0.108 to 0.208 g/L)."
    )


@pytest.mark.parametrize("scale", [Scale.RAW, Scale.LOG])
def test_the_lead_report_omits_the_interval_after_a_run_value_changes(monkeypatch, scale):
    values = (0.9, 1.4, 1.6, 0.9, 1.3, 1.8, 2.0, 1.3, 1.1, 1.6, 1.8, 1.1)
    study = demo_study("Screen", 12, levels=4, values=values, objective="descriptive", scale=scale)
    api = FakeDemoApi([study])
    request = api.request

    def request_after_correction(method, path, **kwargs):
        if "/effects?" in path:
            study["values"] = (values[0], 1.7, *values[2:])
        return request(method, path, **kwargs)

    monkeypatch.setattr(api, "request", request_after_correction)

    [paragraph, *_] = _paragraph(plan_workspace(api))
    assert paragraph["value"].startswith(
        "In this simulated study, the observed mean Titer at harvest was "
        "1.80 g/L over 3 runs for Setpoint 2 g/L and 1.60 g/L over 3 runs for Setpoint 1 g/L. "
        "The 12 runs are overlaid"
    )


def test_an_optimizing_lead_with_hsu_reports_the_two_observed_means():
    values = (0.9, 1.4, 1.6, 0.9, 1.3, 1.8, 2.0, 1.3, 1.1, 1.6, 1.8, 1.1)
    study = demo_study("Screen", 12, levels=4, values=values)

    assert plan_workspace(FakeDemoApi([study]))["lead"]["finding"] == (
        "In this simulated study, the observed mean Titer at harvest was "
        "1.80 g/L over 3 runs for Setpoint 2 g/L and 1.60 g/L over 3 runs for Setpoint 1 g/L."
    )


def test_the_lead_report_makes_no_call_when_the_interval_excludes_zero_below_the_power_threshold():
    # The 0.55 gap exceeds the adjusted half-width of 0.523 and falls below the 80% power threshold.
    values = (0.9, 1.4, 1.95, 0.9, 1.3, 1.8, 2.35, 1.3, 1.1, 1.6, 2.15, 1.1)
    study = demo_study("Screen", 12, levels=4, values=values, objective="descriptive")

    assert plan_workspace(FakeDemoApi([study]))["lead"]["finding"] == (
        "In this simulated study, Setpoint 2 g/L had the highest observed mean Titer at harvest: "
        "2.15 g/L over 3 runs, 0.550 g/L above Setpoint 1 g/L (1.60 g/L over 3 runs)."
    )


@pytest.mark.parametrize(
    ("values", "scale", "finding"),
    [
        (
            (1.0, 2.0, 3.0, 1.5, 2.5, 3.0, 2.0),
            Scale.RAW,
            "3.00 g/L over 2 runs for Setpoint 2 g/L and 2.25 g/L over 2 runs for Setpoint 1 g/L.",
        ),
        (
            (-1.0, -2.0, 1.0, 2.0, 2.0, 3.0),
            Scale.LOG,
            "2.00 g/L over 2 runs for Setpoint 2 g/L and 0.500 g/L over 2 runs for Setpoint 0 g/L.",
        ),
    ],
    ids=["unbalanced", "refused"],
)
def test_the_lead_report_gives_means_only_without_a_balanced_fit(values, scale, finding):
    study = demo_study("Screen", len(values), levels=3, values=values, scale=scale)

    assert plan_workspace(FakeDemoApi([study]))["lead"]["finding"] == (
        "In this simulated study, the observed mean Titer at harvest was " + finding
    )


def test_a_log_scale_interval_survives_a_server_log_one_digit_apart(monkeypatch):
    study = demo_study("Screen", 6, levels=2, values=(1, 2, 2, 4, 4, 8), scale=Scale.LOG)
    api = FakeDemoApi([study])
    request = api.request

    def request_from_another_libm(method, path, **kwargs):
        answer = request(method, path, **kwargs)
        if "/effects?" in path:
            for unit in answer["responses"][0]["fit"]["units"]:
                if unit["response"]:
                    unit["response"] = nextafter(unit["response"], inf)
        return answer

    monkeypatch.setattr(api, "request", request_from_another_libm)

    assert (
        "(95% interval for the ratio of geometric means from 0.416 to 9.63)"
        in (plan_workspace(api)["lead"]["finding"])
    )


def test_the_lead_report_uses_a_ratio_interval_on_the_log_scale():
    study = demo_study("Screen", 6, levels=2, values=(1, 2, 2, 4, 4, 8), scale=Scale.LOG)

    assert plan_workspace(FakeDemoApi([study]))["lead"]["finding"] == (
        "In this simulated study, Setpoint 1 g/L had the highest observed mean Titer at harvest: "
        "4.67 g/L over 3 runs, 2.33 g/L above Setpoint 0 g/L (2.33 g/L over 3 runs). "
        "The difference is not resolved by this experiment "
        "(95% interval for the ratio of geometric means from 0.416 to 9.63)."
    )


def test_a_minimized_response_counts_only_runs_with_a_current_value():
    # Setpoint 0: 3.0, 4.0 and one run without a value; setpoint 1: 5.0, 6.0, 7.0.
    study = demo_study(
        "Screen", 6, levels=2, objective="minimize", values=(3.0, 5.0, 4.0, 6.0, None, 7.0)
    )

    assert plan_workspace(FakeDemoApi([study]))["lead"]["finding"] == (
        "In this simulated study, the observed mean Titer at harvest was "
        "3.50 g/L over 2 runs for Setpoint 0 g/L and 6.00 g/L over 3 runs for Setpoint 1 g/L."
    )


def test_a_targeted_response_names_the_treatment_closest_to_its_target():
    # Means 1.2, 2.4 and 3.5 g/L sit 0.8, 0.4 and 1.5 g/L from the 2 g/L target.
    study = demo_study(
        "Screen",
        6,
        levels=3,
        objective="target",
        target=2.0,
        values=(1.0, 2.5, 4.0, 1.4, 2.3, 3.0),
    )

    assert plan_workspace(FakeDemoApi([study]))["lead"]["finding"] == (
        "In this simulated study, Setpoint 1 g/L came closest to the 2.00 g/L target for "
        "Titer at harvest: a mean of 2.40 g/L over 2 runs, against 1.20 g/L over 2 runs "
        "for Setpoint 0 g/L."
    )


def test_an_ungrouped_lead_states_one_mean_over_its_runs():
    study = demo_study("Golden batch", 6, kind=None, values=(1200.0, 1300.0, 1250.0) * 2)

    assert plan_workspace(FakeDemoApi([study]))["lead"]["finding"] == (
        "In this simulated study, the mean Titer at harvest was 1,250 g/L over 6 runs."
    )


def test_a_lead_without_any_current_value_refuses_the_plan():
    with pytest.raises(ValueError, match="no run has a current 'Titer at harvest'"):
        plan_workspace(FakeDemoApi([demo_study("Screen", 6, levels=2, values=(None,) * 6)]))


def test_a_blocked_study_can_lead_and_reviews_get_one_indicator(journal):
    blocked = demo_study("FP-101 induction DoE", 28, levels=18, blocks=2)
    blocked_lead = demo_study("FP-505 blocked setpoint screen", 12, levels=6, blocks=2)
    campaign = demo_study("FP-411 manufacturing campaign", 24, kind=None)
    api = FakeDemoApi([blocked, blocked_lead, campaign, FEED, SETPOINT])
    plan = plan_workspace(api)

    assert plan["lead"]["study"] == blocked_lead["name"]
    assert _spec(plan, "review-responses")["query"]["experiment_id"] == demo_uuid(
        f"study:{blocked['name']}"
    )
    review, comparison = plan["templates"]
    assert review["bindings"]["experiment_id"] == demo_uuid(f"study:{blocked['name']}")
    assert [item["item_key"] for item in review["items"]] == [
        "response_table",
        "indicator",
        "narrative",
    ]
    assert len(comparison["bindings"]["run_ids"]) == SETPOINT["runs"]

    apply_plan(api, plan, journal, interval_s=0)
    assert verify(api, plan)["boards"] == 3


@pytest.mark.parametrize(
    ("events", "phases", "expected", "phrase"),
    [
        (
            ("inoculation", "harvest"),
            ("batch", "production"),
            {"phase_filter": "production"},
            "in the production phase",
        ),
        (("inoculation", "cooling"), ("batch",), {"event_anchor": "cooling"}, "from cooling"),
        ((), (), None, None),
    ],
)
def test_the_second_overlay_follows_what_every_run_records(events, phases, expected, phrase):
    study = demo_study("Screen", 6, levels=2, events=events, phases=phases)
    plan = plan_workspace(FakeDemoApi([study]))

    assert plan["lead"]["alignment"] == expected
    assert ("aligned-overlay" in _slugs(plan)) == (expected is not None)
    if phrase is not None:
        assert _spec(plan, "aligned-overlay")["title"].endswith(f" {phrase}")
        checks = _spec(plan, "review-notes")["blocks"][-1]["items"]
        assert checks[1][0]["value"] == f"The second chart shows the same runs {phrase}."


def test_an_ungrouped_study_leads_only_when_no_study_varies():
    plan = plan_workspace(FakeDemoApi([demo_study("Golden batch", 6, kind=None)]))

    assert plan["lead"]["study"] == "Golden batch"
    assert "group_by" not in _spec(plan, "lead-responses")["query"]
    assert "review-responses" not in _slugs(plan)
    assert [template["key"] for template in plan["templates"]] == ["study-response-review:v4"]


def test_no_study_of_six_to_twelve_runs_refuses_the_plan():
    with pytest.raises(ValueError, match="6 to 12 bound runs"):
        plan_workspace(FakeDemoApi([demo_study("Campaign", 24, levels=4)]))


def test_apply_creates_the_lead_overlay_first_and_verifies(journal):
    api = FakeDemoApi(CORPUS)
    plan = plan_workspace(api)

    created = apply_plan(api, plan, journal, interval_s=0)

    assert api.artifacts[0]["title"] == _spec(plan, "lead-overlay")["title"]
    assert len(api.artifacts) == 8 + 3 + 2
    assert len(api.boards) == 3
    assert set(created["boards"]) == {"lead-review", "study-review", "run-comparison"}
    (report,) = api.publications
    assert report["board_id"] == created["boards"]["lead-review"]
    assert report["title"] == "FP-510 methanol setpoint optimization: process review"
    assert report["citations"]["notes"] == ["overlay", "responses"]
    assert verify(api, plan) == {
        "artifacts": 8,
        "boards": 3,
        "lead_overlay": api.artifacts[0]["id"],
    }


def test_a_rerun_creates_nothing_with_or_without_its_journal(journal, tmp_path):
    api = FakeDemoApi(CORPUS)
    plan = plan_workspace(api)
    apply_plan(api, plan, journal, interval_s=0)
    sent = len(api.posts)

    apply_plan(api, plan, Journal(journal.path, journal.data["identity"]), interval_s=0)
    assert len(api.posts) == sent

    apply_plan(api, plan, Journal(tmp_path / "other.json", {"plan_digest": "d"}), interval_s=0)
    assert (len(api.artifacts), len(api.boards), len(api.publications)) == (13, 3, 1)
    verify(api, plan)


def test_a_throttled_command_is_sent_again(journal):
    api = FakeDemoApi(CORPUS)
    api.throttle = 2

    apply_plan(api, plan_workspace(api), journal, interval_s=0)

    assert len(api.boards) == 3


def test_an_older_chart_refuses_the_apply_and_fails_verification(journal):
    api = FakeDemoApi(CORPUS)
    api.add_artifact("timeseries:v1", "Scratch overlay")
    plan = plan_workspace(api)

    with pytest.raises(RuntimeError, match="Scratch overlay"):
        apply_plan(api, plan, journal, interval_s=0)
    assert api.posts == []
    with pytest.raises(RuntimeError, match="oldest timeseries artifact is 'Scratch overlay'"):
        verify(api, plan)


def test_verification_names_missing_artifacts_and_boards(journal):
    api = FakeDemoApi(CORPUS)
    plan = plan_workspace(api)
    with pytest.raises(RuntimeError) as empty:
        verify(api, plan)
    assert "artifact lead-overlay" in str(empty.value)
    assert "oldest timeseries artifact is None" in str(empty.value)

    apply_plan(api, plan, journal, interval_s=0)
    api.boards[0]["items"].pop()
    api.artifacts[3]["head_materialization_id"] = None
    api.publications.clear()

    with pytest.raises(RuntimeError) as partial:
        verify(api, plan)
    assert f"board {plan['boards'][0]['title']!r}: found" in str(partial.value)
    assert f"board {plan['boards'][0]['title']!r} has no published report" in str(partial.value)
    assert "artifact kpi-mean" in str(partial.value)
