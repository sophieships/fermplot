"""Demo content planning rule, idempotent authoring and verification against a fake API."""

import pytest

from app.db import author_demo_boards
from app.db.author_demo_boards import apply_plan, verify
from app.db.demo_board_plan import plan_workspace
from app.db.study_api import Journal
from tests.demo_board_fixtures import FakeDemoApi, demo_study, demo_uuid

SETPOINT = demo_study(
    "FP-510 methanol setpoint optimisation",
    12,
    levels=4,
    responses=(
        ("Product at harvest", "product_concentration"),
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
    assert "group_by" not in _spec(plan, "kpi-mean")["query"]
    assert _spec(plan, "review-responses")["query"]["experiment_id"] == demo_uuid(
        f"study:{INDUCTION['name']}"
    )
    review, comparison = plan["templates"]
    assert review["key"] == "study-response-review:v1"
    assert review["bindings"]["experiment_id"] == demo_uuid(f"study:{INDUCTION['name']}")
    assert comparison["key"] == "run-comparison:v1"
    assert len(comparison["bindings"]["run_ids"]) == FEED["runs"]
    (board,) = plan["boards"]
    assert [(i["item_key"], i["layout"]["column_span"]) for i in board["items"]] == [
        ("overlay", 8),
        ("kpi-mean", 4),
        ("kpi-maximum", 4),
        ("kpi-minimum", 4),
        ("aligned", 12),
        ("responses", 12),
        ("notes", 12),
    ]


def test_a_blocked_study_gets_the_review_table_but_never_a_kpi():
    blocked = demo_study("FP-101 induction DoE", 28, levels=18, blocks=2)
    blocked_lead = demo_study("FP-505 blocked setpoint screen", 12, levels=6, blocks=2)
    campaign = demo_study("FP-411 manufacturing campaign", 24, kind=None)
    plan = plan_workspace(FakeDemoApi([blocked, blocked_lead, campaign, FEED, SETPOINT]))

    assert plan["lead"]["study"] == SETPOINT["name"]
    assert _spec(plan, "review-responses")["query"]["experiment_id"] == demo_uuid(
        f"study:{blocked['name']}"
    )
    review, comparison = plan["templates"]
    assert review["bindings"]["experiment_id"] == demo_uuid(f"study:{campaign['name']}")
    assert len(comparison["bindings"]["run_ids"]) == FEED["runs"]


@pytest.mark.parametrize(
    ("events", "phases", "expected"),
    [
        (("inoculation", "harvest"), ("batch", "production"), {"phase_filter": "production"}),
        (("inoculation", "cooling"), ("batch",), {"event_anchor": "cooling"}),
        ((), (), None),
    ],
)
def test_the_second_overlay_follows_what_every_run_records(events, phases, expected):
    study = demo_study("Screen", 6, levels=2, events=events, phases=phases)
    plan = plan_workspace(FakeDemoApi([study]))

    assert plan["lead"]["alignment"] == expected
    assert ("aligned-overlay" in _slugs(plan)) == (expected is not None)


def test_an_ungrouped_study_leads_only_when_no_study_varies():
    plan = plan_workspace(FakeDemoApi([demo_study("Golden batch", 6, kind=None)]))

    assert plan["lead"]["study"] == "Golden batch"
    assert "group_by" not in _spec(plan, "lead-responses")["query"]
    assert "review-responses" not in _slugs(plan)
    assert [template["key"] for template in plan["templates"]] == ["study-response-review:v1"]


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
    assert (len(api.artifacts), len(api.boards)) == (13, 3)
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

    with pytest.raises(RuntimeError) as partial:
        verify(api, plan)
    assert f"board {plan['boards'][0]['title']!r}" in str(partial.value)
    assert "artifact kpi-mean" in str(partial.value)
