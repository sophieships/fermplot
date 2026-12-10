"""Exercise manifest-based tolerance selection through the scoring command."""

import json

import pytest

from scripts.analysis_scoring import score
from scripts.analysis_scoring.results import Measured, Quantity


@pytest.fixture
def scoring_corpus(tmp_path, monkeypatch):
    quantity = Quantity("relative_error", lambda run: Measured(1.03, 1.0))
    monkeypatch.setattr(score, "QUANTITIES", (quantity,))
    tolerances = tmp_path / "tolerances.json"
    monkeypatch.setattr(score, "TOLERANCES_PATH", tolerances)
    tolerances.write_text(
        json.dumps(
            {
                "minimum_runs": {"median": 1, "p95": 20},
                quantity.key: {
                    "median": 0.025,
                    "p95": 0.135,
                    "overrides": {"yeast": {"median": 0.035, "p95": 0.135, "reason": "Model mix"}},
                },
                "campaigns": {
                    campaign: {
                        quantity.key: {
                            "ALL": {"median": 0.045, "p95": 0.135, "reason": "Campaign mix"}
                        }
                    }
                    for campaign in ("company_history_preview", "company_history_1k")
                },
            }
        )
    )
    (tmp_path / "run.csv").write_text("Time (h)\n0\n")
    (tmp_path / "run.truth.json").write_text('{"model_key":"yeast","series_groups":[]}')
    return tmp_path, tolerances


@pytest.mark.parametrize("campaign", ["company_history_preview", "company_history_1k"])
def test_campaign_limits_judge_a_subset_of_the_manifest(scoring_corpus, campaign, capsys):
    directory, _ = scoring_corpus
    entries = [{"csv_path": name, "campaign": campaign} for name in ("run.csv", "another_run.csv")]
    (directory / "manifest.jsonl").write_text(
        "".join(f"{json.dumps(entry)}\n" for entry in entries)
    )

    assert score.main([str(directory)]) == 0
    output = capsys.readouterr().out
    assert "4.5% / -" in output
    assert "all 2 judged rows pass" in output


@pytest.mark.parametrize("campaign", ["unconfigured", None])
def test_corpus_without_configured_campaign_uses_default_limits(scoring_corpus, campaign, capsys):
    directory, _ = scoring_corpus
    if campaign is not None:
        (directory / "manifest.jsonl").write_text(json.dumps({"campaign": campaign}) + "\n")

    assert score.main([str(directory)]) == 1
    output = capsys.readouterr().out
    assert "2.5% / -" in output
    assert "1 of 2 judged rows breach" in output


def test_malformed_campaign_limit_refuses_with_its_key(scoring_corpus, capsys):
    directory, tolerances = scoring_corpus
    document = json.loads(tolerances.read_text())
    document["campaigns"]["company_history_preview"]["relative_error"]["ALL"]["median"] = "4.5%"
    tolerances.write_text(json.dumps(document))

    assert score.main([str(directory)]) == 2
    assert "campaigns.company_history_preview.relative_error.ALL: median" in capsys.readouterr().err
