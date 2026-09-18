"""Physical-step refinement and event delivery contracts for the six families."""

from copy import deepcopy
from decimal import Decimal, localcontext
from importlib import import_module

import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms import core
from scripts.synth_data.organisms.registry import get_simulator
from scripts.synth_data.studies.recipes import history_runs

PROGRAMS = ("FP-ECP-101", "FP-MAB-310", "FP-KOM-510", "FP-YEA-610", "FP-BAC-720", "FP-PEN-810")


def _recipe(program):
    return next(
        RunRecipe.model_validate(h.overrides)
        for h in history_runs()
        if h.overrides["program"] == program
    )


def _capture(monkeypatch, recipe, *, held=False, harvest=None, sample_at_feed=False):
    original = core.run_reactor
    cascade = core._apply_cascade
    captured = {}
    held_values = []

    class Captured(Exception):
        pass

    def apply_cascade(config, state):
        if held and state.time_h >= 21:
            if not held_values:
                held_values.extend(
                    (state.agitation_rpm, state.airflow_vvm, state.o2_fraction, state.controller_u)
                )
            state.agitation_rpm, state.airflow_vvm, state.o2_fraction, state.controller_u = (
                held_values
            )
        else:
            cascade(config, state)
        captured["last_advanced"] = (state.temp_c, state.ph, state.controller_u)

    def run(recipe, family, config, feeds, **kwargs):
        if harvest is not None:
            recipe = recipe.model_copy(update={"duration_h": harvest(family)})
        captured.update(
            inputs=deepcopy(
                (kwargs["planned"], {k: v for k, v in vars(family).items() if k != "recipe"})
            ),
            boundaries=kwargs["event_times_h"],
            feed_densities={name: feed.density_kg_per_l for name, feed in feeds.items()},
            deliveries=[],
            samples=[],
            raw_mu=[],
            inventories=[],
            calls={"rates": 0, "feeds": 0, "boluses": 0},
            recipe=recipe,
            physical_substeps=config.physical_substeps,
        )
        if sample_at_feed:
            monkeypatch.setattr(
                core,
                "sample_schedule",
                lambda *args, **kwargs: [
                    0.0,
                    family.feed_start_h,
                    recipe.duration_h,
                ],
            )
        captured["sample_volume_l"] = config.sample_volume_l
        captured["carbon_factors"] = {
            name: core.compound_of(family, name).carbon_mol_per_g
            for name in (*kwargs["initial_species"], family.dead_species)
        }
        captured["biomass_carbon"] = (
            family.biomass_g_per_unit * core.COMPOUNDS["biomass"].carbon_mol_per_g
        )
        captured["product_carbon"] = core.COMPOUNDS[family.product_compound].carbon_mol_per_g
        captured["sample_volumes"] = []
        columns = family.columns
        sample_count = 0

        def observe(state, rates, ctx):
            nonlocal sample_count
            if state.sample_count != sample_count:
                captured["samples"].append(state.time_h)
                captured["sample_volumes"].append(state.sampled_l)
                sample_count = state.sample_count
            captured["raw_mu"].append(rates.mu)
            captured["inventories"].append(min(state.x, state.p, *state.species.values()))
            return dict(columns(state, rates, ctx), physical_do=state.do_percent)

        monkeypatch.setattr(family, "columns", observe)
        for name in ("rates", "feeds", "boluses"):
            callback = getattr(family, name)

            def counted(state, ctx, callback=callback, name=name):
                captured["calls"][name] += 1
                value = callback(state, ctx)
                if name == "boluses" and value:
                    captured["deliveries"].append((state.time_h, dict(value)))
                return value

            monkeypatch.setattr(family, name, counted)
        captured["result"] = original(recipe, family, config, feeds, **kwargs)
        captured["bolus_count"] = getattr(family, "bolus_count", 0)
        captured["accounted_sample_l"] = getattr(family, "_last_sampled_l", None)
        captured["feed_start"] = family.feed_start_h
        captured["bolus_interval"] = getattr(family, "bolus_interval_h", None)
        raise Captured

    with monkeypatch.context() as scoped:
        scoped.setattr(core, "_apply_cascade", apply_cascade)
        for module in (
            "ecoli_glucose",
            "cho_fed_batch",
            "pichia_methanol",
            "yeast_ethanol",
            "bacillus_secreted",
            "penicillium_penicillin",
        ):
            scoped.setattr(
                import_module(f"scripts.synth_data.organisms.{module}"), "run_reactor", run
            )
        with pytest.raises(Captured):
            get_simulator(recipe.model_key)(recipe)
    return captured


def _mean_our(rows, start, end):
    return sum(
        a["OUR (mmol/L*hr)"] * max(0, min(end, b["Time (h)"]) - max(start, a["Time (h)"]))
        for a, b in zip(rows, rows[1:])
    ) / (end - start)


def _metrics(capture):
    result = capture["result"]
    rows = result.rows
    band = [r["physical_do"] for r in rows if 21 <= r["Time (h)"] <= 23]
    integral = sum(
        a["OUR (mmol/L*hr)"] * (b["Time (h)"] - a["Time (h)"]) for a, b in zip(rows, rows[1:])
    )
    mean = _mean_our(rows, 21, 23)
    titer = (
        result.state.species["ethanol"]
        if capture["recipe"].program == "FP-YEA-610"
        else result.state.p
    )
    return min(r["physical_do"] for r in rows), max(band) - min(band), mean, integral, titer


@pytest.mark.parametrize("program", PROGRAMS)
def test_six_family_physical_refinement(monkeypatch, program):
    recipe = _recipe(program)
    coarse = _capture(monkeypatch, recipe)
    fine = _capture(monkeypatch, recipe.model_copy(update={"dt_h": recipe.dt_h / 2}))
    assert coarse["inputs"] == fine["inputs"]
    assert coarse["boundaries"] == fine["boundaries"]
    assert coarse["result"].calibration == fine["result"].calibration
    assert coarse["samples"] == fine["samples"]
    assert [t for t, _ in coarse["deliveries"]] == [t for t, _ in fine["deliveries"]]
    a, b = _metrics(coarse), _metrics(fine)
    assert abs(a[0] - b[0]) <= 0.75
    assert abs(a[1] - b[1]) <= 1.0
    assert abs(a[2] - b[2]) <= max(0.1, 0.02 * abs(b[2]))
    assert abs(a[3] - b[3]) <= 0.02 * abs(b[3])
    assert abs(a[4] - b[4]) <= max(0.001, 0.01 * abs(b[4]))
    if program == "FP-KOM-510":
        start = coarse["inputs"][1]["methanol_start_h"] + 6.0
        coarse_mean = _mean_our(coarse["result"].rows, start, start + 5.0)
        fine_mean = _mean_our(fine["result"].rows, start, start + 5.0)
        assert abs(coarse_mean - fine_mean) <= max(0.1, 0.02 * abs(fine_mean))
    for capture in (coarse, fine):
        assert capture["physical_substeps"] == (256 if program == "FP-KOM-510" else 32)
        result = capture["result"]
        times = [r["Time (h)"] for r in result.rows]
        assert times[-1] == recipe.duration_h
        for column in ("OUR (mmol/L*hr)", "CER (mmol/L*hr)", "Specific Growth Rate (1/h)"):
            assert result.rows[-1][column] == result.rows[-2][column]
        assert sum(
            a["CER (mmol/L*hr)"] * a["Vessel Volume (L)"] * (b["Time (h)"] - a["Time (h)"]) / 1000
            for a, b in zip(result.rows, result.rows[1:])
        ) == pytest.approx(result.state.co2_mol)
        assert (
            max(b - a for a, b in zip(times, times[1:]))
            <= capture["recipe"].dt_h / capture["physical_substeps"] + 1e-10
        )
        assert all(t in times for t in capture["boundaries"] if 0 <= t < recipe.duration_h)
        assert capture["samples"] == [t for t in result.sample_times_h if t > 0]
        assert all(n == len(times) - 1 for n in capture["calls"].values())
        assert min(capture["inventories"]) >= 0
        assert all(
            0 <= row["Specific Growth Rate (1/h)"] <= raw + 1e-12
            for row, raw in zip(result.rows, capture["raw_mu"])
        )
        assert result.balance["carbon_closure_fraction"] <= 0.03
        assert result.balance["volume_closure_l"] <= 1e-4
        assert (result.state.temp_c, result.state.ph, result.state.controller_u) == capture[
            "last_advanced"
        ]
        assert (
            len(core.reporting_grid_rows(result.rows, capture["recipe"].dt_h))
            == round(recipe.duration_h / capture["recipe"].dt_h) + 1
        )
        if program == "FP-BAC-720":
            assert capture["accounted_sample_l"] == result.state.sampled_l
        if program == "FP-MAB-310":
            nutrient_times = [t for t, volumes in capture["deliveries"] if "bolus_feed" in volumes]
            assert nutrient_times == [
                capture["feed_start"] + i * capture["bolus_interval"]
                for i in range(capture["bolus_count"])
            ]
            cumulative_kg = 0.0
            for time_h, volumes in capture["deliveries"]:
                cumulative_kg += sum(
                    volume * capture["feed_densities"][name] for name, volume in volumes.items()
                )
                row = next(r for r in result.rows if r["Time (h)"] == time_h)
                assert row["Feed Delivered (kg)"] == pytest.approx(cumulative_kg)
            for name, volume in result.state.feed_l.items():
                assert volume == pytest.approx(
                    sum(v.get(name, 0) for _, v in capture["deliveries"])
                )


@pytest.mark.parametrize("held", [False, True])
def test_ecoli_600001_has_no_substrate_limit_cycle(monkeypatch, held):
    recipe = _recipe("FP-ECP-101")
    assert recipe.seed == 600001
    coarse = _metrics(_capture(monkeypatch, recipe, held=held))
    fine = _metrics(
        _capture(monkeypatch, recipe.model_copy(update={"dt_h": recipe.dt_h / 2}), held=held)
    )
    assert coarse[1] <= 2.0
    assert fine[1] <= 2.0
    assert abs(coarse[1] - fine[1]) <= 1.0


def test_cho_harvest_excludes_new_bolus_but_delivers_prior_one(monkeypatch):
    recipe = _recipe("FP-MAB-310")
    at_boundary = _capture(
        monkeypatch, recipe, harvest=lambda family: family.feed_start_h + family.bolus_interval_h
    )
    just_after = _capture(
        monkeypatch,
        recipe,
        harvest=lambda family: family.feed_start_h + family.bolus_interval_h + 0.001,
    )
    assert at_boundary["bolus_count"] == 1
    assert just_after["bolus_count"] == 2
    for capture in (at_boundary, just_after):
        assert all(t < capture["result"].state.time_h for t, _ in capture["deliveries"])
        assert capture["result"].state.feed_l["bolus_feed"] == pytest.approx(
            sum(v.get("bolus_feed", 0) for _, v in capture["deliveries"])
        )
        assert capture["result"].state.temp_c == capture["last_advanced"][0]


@pytest.mark.parametrize(
    ("pool", "available", "net", "ks", "dt"),
    [
        (
            5.551115123125783e-17,
            5.551115123125783e-17,
            1.195194351556 * 5.551115123125783e-17 / (0.15 + 5.551115123125783e-17),
            0.15,
            0.0125,
        ),
        (1.0, 1.0, 1.0, 1.0, 1e-18),
        (10.0, 10.0, 2.0 * 10.0 / 10.15, 0.15, 0.0125),
        (0.1, 0.2, 0.3, 0.15, 0.0125),
        (5e-324, 5e-324, 5e-324, 0.15, 0.0015625),
        (1.5e-323, 1.5e-323, 5e-324, 0.2, 0.003125),
        (5e-324, 0.0001, 0.1, 0.15, 0.0015625),
        (1e-310, 0.0001, 0.1, 0.15, 0.0015625),
    ],
)
def test_implicit_monod_limit_preserves_small_pools_and_intervals(pool, available, net, ks, dt):
    with localcontext() as ctx:
        ctx.prec = 800
        conc, a, raw, k, step = map(Decimal.from_float, (pool, available, net, ks, dt))
        rate = raw * (k + conc) / conc
        b = k + step * rate - a
        endpoint = (-b + (b * b + 4 * k * a).sqrt()) / 2
        expected = min(1.0, float((a - endpoint) / (step * raw)))
    multiplier = core._implicit_monod_limit(pool, available, net, ks, dt)
    assert multiplier == pytest.approx(expected, rel=1e-14, abs=0.0)
    assert 0.0 < multiplier <= 1.0
    assert available - dt * (net * multiplier) >= 0.0


def test_trace_substrate_does_not_stop_other_substrate_respiration(monkeypatch):
    from types import SimpleNamespace

    import numpy as np

    from scripts.synth_data.organisms.yeast_ethanol import DEFAULTS

    recipe = _recipe("FP-YEA-610").model_copy(update={"dt_h": 0.05, "duration_h": 0.0015625})
    config = core.microbial_reactor_config(2.0, DEFAULTS, initial_volume_l=1.0)
    family = SimpleNamespace(
        product_compound="ethanol",
        biomass_g_per_unit=1.0,
        dead_species="dead_cells",
        hidden_species=set(),
        species_compounds={"dead_cells": "biomass"},
        rates=lambda state, ctx: core.Rates(
            consumption={"glucose": 5e-324, "ethanol": 0.1},
            saturation={"glucose": 0.15},
        ),
        feeds=lambda state, ctx: {},
        boluses=lambda state, ctx: {},
        temperature_setpoint=lambda time, ctx: config.temperature_c,
        columns=lambda state, rates, ctx: {},
    )
    monkeypatch.setattr(core, "sample_schedule", lambda *args, **kwargs: [0.0, recipe.duration_h])
    result = core.run_reactor(
        recipe,
        family,
        config,
        {},
        planned=DEFAULTS,
        rng=np.random.default_rng(1),
        initial_species={"glucose": 5e-324, "ethanol": 1.0},
        initial_biomass=0.0,
        initial_custom={},
        lag_h=1.0,
        sampling_profile="test",
        batch_end_h=1.0,
    )
    ethanol = core.COMPOUNDS["ethanol"]
    raw_our = 0.1 * ethanol.carbon_mol_per_g * ethanol.degree_of_reduction / 4.0 * 1000.0
    expected_ratio = 1.0 / (1.0 + recipe.duration_h)
    assert result.rows[0]["OUR (mmol/L*hr)"] == pytest.approx(raw_our * expected_ratio)
    assert result.state.species["ethanol"] == pytest.approx(
        1.0 - 0.1 * expected_ratio * recipe.duration_h
    )


@pytest.mark.parametrize("dt_h", [0.05, 0.025])
def test_yeast_504001_keeps_respiring_after_glucose_depletion(monkeypatch, dt_h):
    from tests.test_synth_yeast import PROGRAM_610

    recipe = RunRecipe(
        name="late_respiration",
        seed=504001,
        **{
            **PROGRAM_610,
            "program": "FP-YEA-620",
            "duration_h": 60.0,
            "feed_start_h": 10.0,
            "induction_h": 10.0,
            "dt_h": dt_h,
        },
    )
    capture = _capture(monkeypatch, recipe)
    rows = capture["result"].rows
    late = [row for row in rows if row["Time (h)"] >= 45.0]
    assert max(row["Glucose (g/L)"] for row in late) < 1e-10
    assert min(row["OUR (mmol/L*hr)"] for row in late) > 0.0
    assert late[-1]["Ethanol (g/L)"] < late[0]["Ethanol (g/L)"]
    assert capture["result"].balance["carbon_closure_fraction"] <= 0.03
    assert capture["result"].balance["volume_closure_l"] <= 1e-4


def test_cho_coincident_bolus_is_in_the_withdrawn_sample(monkeypatch):
    capture = _capture(monkeypatch, _recipe("FP-MAB-310"), sample_at_feed=True)
    result = capture["result"]
    row = next(r for r in result.rows if r["Time (h)"] == capture["feed_start"])
    factors = capture["carbon_factors"]
    concentration = (
        row["Viable Cell Density (10^6 cells/mL)"] * capture["biomass_carbon"]
        + row["Product Concentration (g/L)"] * capture["product_carbon"]
        + row["Byproduct Carbon (mol)"] / row["Vessel Volume (L)"]
        + sum(
            row[column] * factors[species]
            for species, column in (
                ("glucose", "Glucose (g/L)"),
                ("lactate", "Lactate (g/L)"),
                ("glutamine", "Glutamine (g/L)"),
                ("amino_acids", "Amino Acids (g/L)"),
                ("dead_cells", "Dead Cells (g/L)"),
            )
        )
    )
    removed = capture["sample_volumes"][0]
    assert removed == pytest.approx(
        min(
            capture["sample_volume_l"],
            0.02 * (row["Vessel Volume (L)"] + removed),
        )
    )
    assert row["Sampled Carbon (mol)"] / removed == pytest.approx(concentration)
    assert any(t == capture["feed_start"] for t, _ in capture["deliveries"])
    assert capture["samples"] == [capture["feed_start"], result.state.time_h]
    assert result.balance["carbon_closure_fraction"] <= 0.03
    assert result.balance["volume_closure_l"] <= 1e-4


def test_pichia_controller_updates_on_resolved_grid(monkeypatch):
    from scripts.synth_data.organisms import pichia_methanol as pichia

    updates = []
    original = pichia.PichiaFamily._step_methanol_controller

    def tracked(family, state, ctx):
        before = family.next_control_h
        original(family, state, ctx)
        if family.next_control_h != before:
            updates.append((state.time_h, before))

    monkeypatch.setattr(pichia.PichiaFamily, "_step_methanol_controller", tracked)
    recipe = _recipe("FP-KOM-510")
    for dt in (recipe.dt_h, recipe.dt_h / 2):
        updates.clear()
        capture = _capture(monkeypatch, recipe.model_copy(update={"dt_h": dt}))
        start = capture["inputs"][1]["methanol_start_h"]
        expected = []
        clock = start + pichia.METHANOL_HOLD_H
        while clock < recipe.duration_h:
            expected.append(clock)
            clock += pichia.METHANOL_CONTROL_INTERVAL_H
        assert updates[0] == (start, -1.0)
        assert updates[1:] == [(clock, clock) for clock in expected]
        assert all(clock in capture["boundaries"] for clock in expected)
        assert all(n == len(capture["result"].rows) - 1 for n in capture["calls"].values())
