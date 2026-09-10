"""Synthetic study mapping and interrupted command replay contracts."""

import json

import pytest

from app.db.adapt_demo_studies import COMPARISON_NAMES, QA_NAMES, Journal, build_plan
from scripts.synth_data.select_demo_corpus import select_entries


def test_selection_preserves_source_identity_and_covers_diversity():
    entries = [
        {
            "program": program,
            "corpus_run_key": f"{program}:{index:03}",
            "site": f"site{index % 5}",
            "scale_l": [2, 15, 250, 2000][index % 4],
            "anomaly_profile": ["normal", "process_development", "underperforming", "pathology"][
                index % 4
            ],
            "csv_sha256": str(index),
        }
        for program in ("A", "B")
        for index in range(24)
    ]
    selected = select_entries(entries)
    assert selected == select_entries(list(reversed(entries)))
    assert len(selected) == 12
    for program in ("A", "B"):
        cohort = [entry for entry in selected if entry["program"] == program]
        assert len(cohort) == 6
        assert len({entry["site"] for entry in cohort}) == 5
        assert len({entry["scale_l"] for entry in cohort}) == 4
        assert len({entry["anomaly_profile"] for entry in cohort}) == 4
    assert all(entry in entries for entry in selected)


def test_plan_maps_only_selected_completed_runs_and_records_source_metadata():
    runs = [
        {"id": name, "name": name, "status": "completed"} for name in (*QA_NAMES, *COMPARISON_NAMES)
    ]
    runs.append({"id": "keep", "name": "existing M1", "status": "completed"})
    response = {
        "label": "Maximum",
        "position": 1,
        "is_primary": True,
        "spec": {
            "input": {
                "metric_id": "00000000-0000-0000-0000-000000000001",
                "source_kind": "measurements",
            },
            "calculation": {"method": "max:v1"},
            "output": {"unit_id": None, "dimensionless": True},
        },
    }
    plan = build_plan([], runs, {"default": [response]})
    assert [len(study["runs"]) for study in plan] == [4, 3]
    assert all(run["id"] != "keep" for study in plan for run in study["runs"])
    assert plan[0]["runs"][0]["conditions"] == {"Source scenario": "1004_temp_warmup"}
    runs[0]["status"] = "running"
    with pytest.raises(ValueError, match="completed source run"):
        build_plan([], runs, {"default": [response]})


def test_journal_replays_original_precondition_after_ambiguous_commit(tmp_path):
    class Api:
        def __init__(self):
            self.calls = []
            self.fail = True

        def request(self, method, path, **kwargs):
            self.calls.append((method, path, kwargs))
            if method == "GET":
                return {"record_revision": "7"}
            if self.fail:
                raise RuntimeError("Connection lost after commit")
            return {"result": {"id": "study"}}

    path = tmp_path / "journal.json"
    identity = {"workspace_id": "sandbox", "plan_digest": "digest"}
    api = Api()
    journal = Journal(path, identity)
    with pytest.raises(RuntimeError, match="Connection lost"):
        journal.command(
            api, "bind", "POST", "/api/experiments/study/runs", {"bindings": []}, "study"
        )
    saved = json.loads(path.read_text())["steps"]["bind"]
    assert saved["headers"]["If-Match"] == '"experiment:study:7"'
    api.fail = False
    resumed = Journal(path, identity)
    resumed.command(api, "bind", "POST", "/api/experiments/study/runs", {"bindings": []}, "study")
    assert api.calls[-1][2]["headers"] == saved["headers"]
    assert len([call for call in api.calls if call[0] == "GET"]) == 1
    count = len(api.calls)
    resumed.command(api, "bind", "POST", "/api/experiments/study/runs", {"bindings": []}, "study")
    assert len(api.calls) == count
    with pytest.raises(ValueError, match="different deployment"):
        Journal(path, {**identity, "workspace_id": "other"})
