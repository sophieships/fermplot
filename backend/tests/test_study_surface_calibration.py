"""Exercise the response-surface calibration instrument on small campaigns."""

import json

import pytest

from scripts.study_calibration import surfaces
from scripts.study_calibration.surfaces import main, tally


def _run(path, campaigns):
    assert (
        main(["--campaigns", str(campaigns), "--base-seed", "2207000000", "--out", str(path)]) == 0
    )
    lines = path.with_suffix(".jsonl").read_text().splitlines()
    return lines[1:]


def test_surface_campaigns_repeat_and_resume_without_rewriting_finished_draws(tmp_path):
    output = tmp_path / "resumed.json"
    first = _run(output, 1)
    resumed = _run(output, 2)
    fresh = _run(tmp_path / "fresh.json", 2)

    assert resumed[: len(first)] == first
    assert len(resumed) == 6
    assert all(json.loads(line)["index"] == 1 for line in resumed[len(first) :])
    assert sorted(resumed) == sorted(fresh)
    assert _run(output, 1) == resumed
    report = json.loads(output.read_text())
    assert report["results"]["A"]["rates"]["center_mean"]["campaigns"] == 1


def test_surface_campaigns_record_the_checks_and_interval_coverage_by_design(tmp_path, monkeypatch):
    versions = set()
    fit = surfaces._fit

    def record_version(surface, responses):
        result = fit(surface, responses)
        versions.add(result.model_version)
        return result

    monkeypatch.setattr(surfaces, "_fit", record_version)
    output = tmp_path / "tiny.json"
    records = [json.loads(line) for line in _run(output, 2)]
    report = json.loads(output.read_text())
    assert versions == {report["instrument"]["study_model_version"]}
    assert {(row["variant"], row["index"]) for row in records} == {
        ("A", 0),
        ("A", 1),
        ("D", 0),
        ("D", 1),
        ("E", 0),
        ("E", 1),
    }
    for row in records:
        design, outcomes = row["variant"], row["outcomes"]
        for measure in (
            "false_lack_of_fit",
            "center_mean",
            "center_prediction",
            "factorial_mean",
            "factorial_prediction",
        ):
            assert isinstance(outcomes[measure], bool)
        if design == "A":
            assert isinstance(outcomes["false_curvature"], bool)
            assert row["curvature_reason"] is None
            assert outcomes["stationary_mean"] is None
        else:
            assert outcomes["false_curvature"] is None
            assert row["curvature_reason"] == "curvature_not_applicable"
            assert isinstance(outcomes["stationary_mean"], bool)
        if design == "E":
            assert outcomes["lack_of_fit_power"] is None
        else:
            assert isinstance(outcomes["lack_of_fit_power"], bool)


def test_surface_tally_counts_outcomes_and_gives_a_wilson_interval():
    records = [{"outcomes": {"center_mean": index < 2}} for index in range(10)]
    estimate = tally(records)["center_mean"]

    assert estimate["count"] == 2
    assert estimate["campaigns"] == 10
    assert estimate["rate"] == 0.2
    assert estimate["wilson_95"] == pytest.approx([0.056682, 0.509838], abs=0.000001)
