"""Physical-step refinement and event delivery contracts for the six families."""

from copy import deepcopy
from importlib import import_module
from itertools import pairwise

import pytest

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.organisms import core
from scripts.synth_data.organisms.registry import get_simulator
from scripts.synth_data.studies.recipes import history_runs

pytestmark = pytest.mark.synth

PROGRAMS = ("FP-ECP-101", "FP-MAB-310", "FP-KOM-510", "FP-YEA-610", "FP-BAC-720", "FP-PEN-810")


def _recipe(program):
    return next(
        RunRecipe.model_validate(h.overrides)
        for h in history_runs()
        if h.overrides["program"] == program
    )


@pytest.mark.parametrize(
    ("records", "window_h", "expected"),
    [
        ([(0, 1, 0), (1, 1, 0.01), (1, 10, 0.01), (2, 1, 0.02)], 1.0, 2.5),
        ([(0, 1, 0), (2, 1, 0.02), (1, 10, 0.01), (1, 1, 0.01)], 1.0, 40 / 13),
        ([(0.2, 1, 0), (0.3, 1, 0.02), (0.4, 1, 0.01)], 0.1, 50.0),
        ([(-1, 100, -1), (0, 1, 0), (1, 3, 0.01), (2, 1, 0.01), (3, 100, 1)], 1.0, 5.0),
        ([(0, 1, 0), (0.5, 1, 0.01)], 1.0, 0.0),
        ([], 1.0, 0.0),
    ],
    ids=("duplicates", "row-order", "float-boundary", "outer-boundaries", "short", "empty"),
)
def test_peak_feed_rate_uses_inclusive_time_windows(records, window_h, expected):
    from scripts.synth_data.organisms.ecoli_glucose import _peak_feed_rate_g_l_h

    rows = [
        {"Time (h)": time, "Vessel Volume (L)": volume, "Glucose Delivered (kg)": delivered}
        for time, volume, delivered in records
    ]
    assert _peak_feed_rate_g_l_h(rows, 0, 2, window_h) == expected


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
            states=[],
            inventories=[],
            calls={"rates": 0, "feeds": 0, "boluses": 0},
            recipe=recipe,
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
        captured["family"] = family
        captured["sample_volume_l"] = config.sample_volume_l
        captured["carbon_factors"] = {
            name: core.compound_of(family, name).carbon_mol_per_g
            for name in (*kwargs["initial_species"], family.dead_species)
        }
        captured["biomass_carbon"] = (
            family.biomass_g_per_unit * core.compound_for("biomass").carbon_mol_per_g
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
            captured["states"].append(
                (state.time_h, state.v, state.x, state.p, dict(state.species))
            )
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
        for a, b in pairwise(rows)
    ) / (end - start)


def _metrics(capture):
    result = capture["result"]
    rows = result.rows
    band = [r["physical_do"] for r in rows if 21 <= r["Time (h)"] <= 23]
    integral = sum(
        a["OUR (mmol/L*hr)"] * (b["Time (h)"] - a["Time (h)"]) for a, b in pairwise(rows)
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
    # Agitation moves in 20 rpm steps. When the controller output sits on a step edge during
    # a DO dip, a 0.1 % difference in that output moves the step by tens of seconds and the
    # dip floor by about a DO point (FP-BAC-720 at feed start: 6.7 % vs 5.6 %).
    assert abs(a[0] - b[0]) <= 1.5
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
        result = capture["result"]
        times = [r["Time (h)"] for r in result.rows]
        assert times[-1] == recipe.duration_h
        for column in ("OUR (mmol/L*hr)", "CER (mmol/L*hr)", "Specific Growth Rate (1/h)"):
            assert result.rows[-1][column] == result.rows[-2][column]
        assert sum(
            a["CER (mmol/L*hr)"] * a["Vessel Volume (L)"] * (b["Time (h)"] - a["Time (h)"]) / 1000
            for a, b in pairwise(result.rows)
        ) == pytest.approx(result.state.co2_mol)
        assert max(b - a for a, b in pairwise(times)) <= capture["recipe"].dt_h / 32 + 1e-10
        assert all(t in times for t in capture["boundaries"] if 0 <= t < recipe.duration_h)
        assert capture["samples"] == [t for t in result.sample_times_h if t > 0]
        assert all(n == len(times) - 1 for n in capture["calls"].values())
        assert min(capture["inventories"]) >= 0
        assert all(
            0 <= row["Specific Growth Rate (1/h)"] <= raw + 1e-12
            for row, raw in zip(result.rows, capture["raw_mu"], strict=True)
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


def test_cho_skips_a_nutrient_bolus_later_than_half_an_interval_before_harvest(monkeypatch):
    recipe = _recipe("FP-MAB-310")
    # The second daily bolus is due at feed start + 24 h; with harvest 36 h after feed start
    # it sits exactly 12 h (half the interval) before harvest and still goes in.
    at_cutoff = _capture(
        monkeypatch,
        recipe,
        harvest=lambda family: family.feed_start_h + 1.5 * family.bolus_interval_h,
    )
    just_inside = _capture(
        monkeypatch,
        recipe,
        harvest=lambda family: family.feed_start_h + 1.5 * family.bolus_interval_h - 0.001,
    )
    assert at_cutoff["bolus_count"] == 2
    assert just_inside["bolus_count"] == 1
    skipped_h = just_inside["feed_start"] + 24.0
    trims = [v for t, v in just_inside["deliveries"] if t == pytest.approx(skipped_h)]
    # The skipped day still gets its glucose trim, without the nutrient feed.
    assert len(trims) == 1 and "bolus_feed" not in trims[0]
    for capture in (at_cutoff, just_inside):
        assert all(t < capture["result"].state.time_h for t, _ in capture["deliveries"])
        assert capture["result"].state.feed_l["bolus_feed"] == pytest.approx(
            sum(v.get("bolus_feed", 0) for _, v in capture["deliveries"])
        )
        assert capture["result"].state.temp_c == capture["last_advanced"][0]


def _one_interval_inventory(monkeypatch, glucose, glucose_rate, feed_concentration=0.0):
    from types import SimpleNamespace

    import numpy as np

    from scripts.synth_data.organisms.yeast_ethanol import DEFAULTS

    recipe = _recipe("FP-YEA-610").model_copy(update={"dt_h": 0.05, "duration_h": 0.0015625})
    config = core.microbial_reactor_config(2.0, DEFAULTS, initial_volume_l=1.0)
    family = SimpleNamespace(
        product_compound="ethanol",
        biomass_g_per_unit=1.0,
        biomass_amount_unit="g",
        dead_species="dead_cells",
        hidden_species=set(),
        species_compounds={"dead_cells": "biomass"},
        rates=lambda state, ctx: core.Rates(
            consumption={"glucose": glucose_rate, "ethanol": 0.1},
        ),
        feeds=lambda state, ctx: (
            {"glucose_feed": 0.64 / ctx.calibration["feed_pump_factor"]}
            if feed_concentration
            else {}
        ),
        boluses=lambda state, ctx: {},
        temperature_setpoint=lambda time, ctx: config.temperature_c,
        columns=lambda state, rates, ctx: {},
    )
    monkeypatch.setattr(core, "sample_schedule", lambda *args, **kwargs: [0.0, recipe.duration_h])
    return core.run_reactor(
        recipe,
        family,
        config,
        {"glucose_feed": core.FeedSolution("glucose_feed", {"glucose": feed_concentration})},
        planned=DEFAULTS,
        rng=np.random.default_rng(1),
        initial_species={"glucose": glucose, "ethanol": 1.0},
        initial_biomass=0.0,
        initial_custom={},
        lag_h=1.0,
        sampling_profile="test",
        batch_end_h=1.0,
    )


def test_inventory_bound_uses_feed_and_preserves_nonnegative_pools(monkeypatch):
    result = _one_interval_inventory(monkeypatch, 0.00001, 0.04, feed_concentration=0.01)
    dt = result.rows[1]["Time (h)"]
    # 0.00001 g initially plus 0.00001 g fed supports 32% of the 0.0000625 g demand.
    multiplier = (0.00001 + 0.00001) / (0.04 * dt)
    raw_our = (
        sum(
            rate * core.COMPOUNDS[name].carbon_mol_per_g * core.COMPOUNDS[name].degree_of_reduction
            for name, rate in (("glucose", 0.04), ("ethanol", 0.1))
        )
        / 4.0
        * 1000.0
    )
    assert multiplier == pytest.approx(0.32)
    assert 0.0 <= multiplier <= 1.0
    assert result.rows[0]["OUR (mmol/L*hr)"] == pytest.approx(raw_our * multiplier)
    assert result.state.species["glucose"] == pytest.approx(0.0, abs=1e-18)
    assert result.state.species["ethanol"] == pytest.approx((1.0 - 0.1 * multiplier * dt) / 1.001)
    assert min(result.state.species.values()) >= 0.0
    assert result.balance["carbon_closure_fraction"] <= 0.03
    assert result.balance["volume_closure_l"] <= 1e-4


def test_trace_substrate_does_not_stop_other_substrate_respiration(monkeypatch):
    result = _one_interval_inventory(monkeypatch, 5e-324, 5e-324)
    ethanol = core.COMPOUNDS["ethanol"]
    raw_our = 0.1 * ethanol.carbon_mol_per_g * ethanol.degree_of_reduction / 4.0 * 1000.0
    assert result.rows[0]["OUR (mmol/L*hr)"] == pytest.approx(raw_our)
    assert result.state.species["ethanol"] == pytest.approx(1.0 - 0.1 * result.rows[1]["Time (h)"])
    assert min(result.state.species.values()) >= 0.0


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


def _bacillus_starved_window(monkeypatch, dt_h):
    """Delay FP-BAC-720's feed to 18 h so glucose is gone from about 11 h until the feed."""
    recipe = _recipe("FP-BAC-720").model_copy(update={"feed_start_h": 18.0, "dt_h": dt_h})
    capture = _capture(monkeypatch, recipe)
    window = [
        index for index, (time, *_rest) in enumerate(capture["states"]) if 12.0 <= time <= 17.0
    ]
    return capture, window


def _electron_inventory_mol(capture, state):
    """Return electrons (mol) held in biomass, product and every dissolved species."""
    family = capture["family"]
    _time, volume, biomass, product, species = state
    cx = core.compound_for("biomass")
    cp = core.COMPOUNDS[family.product_compound]
    held = biomass * family.biomass_g_per_unit * cx.carbon_mol_per_g * cx.degree_of_reduction
    held += product * cp.carbon_mol_per_g * cp.degree_of_reduction
    for name, concentration in species.items():
        compound = core.compound_of(family, name)
        held += concentration * compound.carbon_mol_per_g * compound.degree_of_reduction
    return held * volume


@pytest.mark.parametrize("dt_h", [0.05, 0.025])
def test_bacillus_respires_secondary_carbon_after_glucose_runs_out(monkeypatch, dt_h):
    capture, window = _bacillus_starved_window(monkeypatch, dt_h)
    rows = capture["result"].rows
    states = capture["states"]
    assert capture["feed_start"] > 17.0
    assert max(rows[i]["Glucose (g/L)"] for i in window) < 1e-12
    assert min(rows[i]["Acetate (g/L)"] for i in window) > 2.0
    # Acetate and acetoin oxidation keep the off-gas going (about 8 mmol/L/h at 12 h)
    # and draw both pools down.
    assert min(rows[i]["OUR (mmol/L*hr)"] for i in window) > 5.0
    assert min(rows[i]["CER (mmol/L*hr)"] for i in window) > 4.0
    acetoin = [states[i][4]["acetoin"] for i in window]
    assert all(later < earlier for earlier, later in pairwise(acetoin))
    assert rows[window[-1]]["Acetate (g/L)"] < rows[window[0]]["Acetate (g/L)"] - 0.2
    # No glyoxylate shunt: growth on C2/C4 is capped at 0.30 * 0.011 + 0.38 * 0.020
    # = 0.0109 1/h, under 2 % of the 0.6 1/h glucose rate, and no protein is secreted.
    assert max(capture["raw_mu"][i] for i in window) <= 0.0109
    assert min(capture["raw_mu"][i] for i in window) > 0.0
    # Product concentration moves only by evaporation over the 5 h (under 0.1 mg/L).
    product = [rows[i]["Product Concentration (g/L)"] for i in window]
    assert max(product) - min(product) < 1e-4
    # Electrons leaving the broth inventory between rows equal four per O2 consumed, on
    # every step that has no sample withdrawal.
    sampled = set(capture["samples"])
    for i in window[:-1]:
        if states[i + 1][0] in sampled:
            continue
        lost = _electron_inventory_mol(capture, states[i]) - _electron_inventory_mol(
            capture, states[i + 1]
        )
        step_h = states[i + 1][0] - states[i][0]
        o2 = rows[i]["OUR (mmol/L*hr)"] / 1000.0 * states[i][1] * step_h
        assert lost == pytest.approx(4.0 * o2, rel=1e-6)
    assert capture["result"].balance["carbon_closure_fraction"] <= 0.03
    assert capture["result"].balance["volume_closure_l"] <= 1e-4


def test_bacillus_starved_window_converges_with_timestep(monkeypatch):
    def summary(dt_h):
        capture, window = _bacillus_starved_window(monkeypatch, dt_h)
        rows = capture["result"].rows
        return (
            _mean_our(rows, 12.0, 17.0),
            rows[window[0]]["Acetate (g/L)"] - rows[window[-1]]["Acetate (g/L)"],
            capture["states"][window[0]][4]["acetoin"]
            - capture["states"][window[-1]][4]["acetoin"],
        )

    coarse, fine = summary(0.05), summary(0.025)
    for a, b in zip(coarse, fine, strict=True):
        assert a == pytest.approx(b, rel=0.02)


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
