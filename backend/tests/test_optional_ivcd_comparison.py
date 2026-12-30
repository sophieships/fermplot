"""Publish viable-cell integrals whose optional reported IVCD cannot be compared."""

import pytest

from app.services.balance.evaluator import retain_balance_result
from tests.balance_response_fixtures import (
    _cells,
    _compute,
    _define,
    _review_metrics,
    balance_spec,
)
from tests.balance_response_fixtures import jobs_lab as jobs_lab
from tests.retained_balance_fixtures import _activate, _declare_probe, _online, _post_preview
from tests.retained_balance_fixtures import lab as lab
from tests.retained_execution_fixtures import scalar_fixture as scalar_fixture
from tests.retained_replay import replay_retained_balance

pytestmark = pytest.mark.integration

REPORTED = "run.reported_ivcd"
CELLS = {"Viable cells": ("viable_cell_density", "cells/mL")}
IVCD = {"Imported IVCD": ("ivcd", "10^6 cell day/mL")}


def _integrals(lab):
    """Record a run whose own IVCD from 24 h to 72 h is 4.0e9 cell-days/L."""
    _review_metrics(lab, viable_cell_density="cells/mL", ivcd="10^6 cell day/mL")
    _online(
        lab,
        "viable-cells.csv",
        "0,1,500000\n24,1,1000000\n48,1.05,2000000\n72,1.1,3000000\n",
        {"Volume": ("vessel_volume", "L")} | CELLS,
    )
    _declare_probe(lab)
    spec = balance_spec("viable_cell_integrals:v1", biomass=lab.metrics["viable_cell_density"][0])
    spec["inputs"]["biomass"]["source_kind"] = "measurements"
    spec["calculation"]["parameters"]["max_bracket_gap_hours"] = 24
    spec["selection"] = {"window": {"kind": "interval", "start_hours": 24, "end_hours": 72}}
    return spec


def _agreed_result(lab, spec):
    """Return the result and inputs on which the worker, a fresh read and a replay agree."""
    definitions = _define(lab, Integrals=spec)
    _activate(lab)
    _compute(lab, definitions)
    cell = _cells(lab, definitions)["Integrals"]
    assert (cell["freshness"], cell["unavailable_reason"]) == ("current", None)
    preview = _post_preview(lab, spec)
    assert preview.status_code == 200, preview.text
    assert preview.json()["result"] == cell["scalar"]
    context, _, replayed = replay_retained_balance(
        lab.fixture.engine,
        lab.fixture.actor,
        cell["input_manifest_id"],
        storage_root=lab.fixture.root,
        checkpoint=lambda: None,
    )
    assert retain_balance_result(replayed).model_dump(mode="json") == cell["scalar"]
    inputs = context.model_dump(mode="json")["inputs"]
    assert preview.json()["snapshot"]["inputs"] == inputs
    return cell["scalar"], inputs


@pytest.mark.parametrize(
    ("sources", "value", "reason", "eligible"),
    [
        ([], None, None, None),
        (["0,0\n24,0.8\n48,2.3\n72,4.8\n"], 4.0e9, None, 1),
        (["12,0.4\n36,1.2\n60,3.55\n84,6.05\n"], 4.0e9, None, 1),
        (["12.2,0.4\n36.2,1.2\n60.4,3.55\n84.4,6.05\n"], 3.965e9, None, 1),
        (["12.2,0.4\n36.200277778,1.2\n72,4.8\n"], None, "bracket_too_wide", 1),
        (["24,0.8\n60.4,3.55\n84.400277778,6.05\n"], None, "bracket_too_wide", 1),
        (["0,0\n72,4.8\n"], None, "bracket_too_wide", 1),
        (["0,0\n24,0.8\n48,2.3\n"], None, "no_online_bracket", 1),
        (["0,0\n24,0.8\n72,4.8\n", "0,0\n24,0.9\n72,5.1\n"], None, "acquisition_ambiguous", 2),
        (["0,0\n24,0.8\n24,0.9\n72,4.8\n"], None, "repeated_time", 1),
    ],
    ids=[
        "no-source",
        "one-source",
        "gap-at-cap",
        "fractional-gap-at-cap",
        "start-one-second-over-cap",
        "end-one-second-over-cap",
        "gap-over-cap",
        "unbracketed",
        "ambiguous",
        "repeated-time",
    ],
)
def test_the_computed_integral_stands_without_a_usable_reported_ivcd(
    jobs_lab, sources, value, reason, eligible
):
    lab = jobs_lab
    spec = _integrals(lab)
    for index, readings in enumerate(sources):
        _online(lab, f"reported-{index}.csv", readings, IVCD)

    result, inputs = _agreed_result(lab, spec)
    assert result["value"] == pytest.approx(4.25e9)
    integrals = result["viable_cell_integrals"]
    assert integrals["ivcd_cell_days_per_l"] == pytest.approx(4.0e9)
    assert integrals.get("reported_reason") == reason
    if value is None:
        assert integrals["reported"] is None
    else:
        assert integrals["reported"]["value_cell_days_per_l"] == pytest.approx(value)

    if eligible is None:
        assert REPORTED not in inputs and REPORTED not in result["accounting"]
        return
    evidence = inputs[REPORTED]
    assert evidence["eligible_acquisition_count"] == eligible
    unused = reason in {"acquisition_ambiguous", "repeated_time"}
    assert (evidence["acquisition"] is None) is (eligible > 1)
    assert evidence["reason"] == (reason if unused else None)
    assert result["unread_inputs"] == ([REPORTED] if unused else [])
    assert evidence["accounting"] == result["accounting"][REPORTED]
    assert bool(sum(evidence["accounting"].values())) is not unused


def test_an_ambiguous_required_density_still_refuses(jobs_lab):
    lab = jobs_lab
    spec = _integrals(lab)
    _online(lab, "second-counter.csv", "0,600000\n24,1100000\n48,2100000\n72,3100000\n", CELLS)

    result, inputs = _agreed_result(lab, spec)
    assert (result["outcome"], result["reason"], result["role"], result["value"]) == (
        "ambiguous",
        "acquisition_ambiguous",
        "biomass",
        None,
    )
    assert "viable_cell_integrals" not in result
    assert inputs["biomass"]["eligible_acquisition_count"] == 2
