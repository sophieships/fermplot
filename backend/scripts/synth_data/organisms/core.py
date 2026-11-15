"""Shared mechanistic core for the synthetic organism families.

Every family supplies specific rates (growth, substrate consumption, product and byproduct
formation), feed programs and its own columns. The core integrates biomass, dissolved
species, product and volume with explicit Euler steps (dissolved oxygen with an exact
exponential sub-step so the fast kLa dynamics stay stable), derives OUR from an electron
balance and CER from a carbon balance, runs the DO cascade (agitation steps, then aeration,
then O2 enrichment), a ramped temperature controller and a pulsed base pH controller,
withdraws sample volume on the shared sample schedule, and audits carbon and volume.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any, Protocol

import numpy as np

from scripts.synth_data.models import RunRecipe
from scripts.synth_data.sensors import sample_schedule

CARBON_MOLAR_MASS_G_PER_MOL = 12.011
GAS_MOL_PER_L_PER_H_PER_VVM = 60.0 / 22.4  # ideal gas at STP
AIR_O2_FRACTION = 0.2095
AIR_CO2_FRACTION = 0.0004
O2_ENRICHMENT_START_U = 0.8


@dataclass(frozen=True)
class Compound:
    """Elemental bookkeeping for one carbon-bearing species."""

    molar_mass_g_per_mol: float
    carbon_atoms: float
    degree_of_reduction: float  # electrons per C-mol, NH3 reference for nitrogen

    @property
    def carbon_mol_per_g(self) -> float:
        """Return moles of carbon per gram."""
        return self.carbon_atoms / self.molar_mass_g_per_mol


# Degrees of reduction follow the standard NH3/H2O/CO2 reference (Roels 1983).
# source: TODO L1 (elemental compositions are textbook values)
COMPOUNDS: dict[str, Compound] = {
    "glucose": Compound(180.156, 6, 4.0),
    "glycerol": Compound(92.094, 3, 4.667),
    "methanol": Compound(32.042, 1, 6.0),
    "lactose": Compound(342.297, 12, 4.0),
    "acetate": Compound(60.052, 2, 4.0),
    # Acetoin C4H8O2, the second B. subtilis overflow product; more reduced than acetate,
    # so excreting it raises RQ. source: docs/synthetic-corpus-sources.md §5
    "acetoin": Compound(88.106, 4, 5.0),
    "ethanol": Compound(46.069, 2, 6.0),
    "lactate": Compound(90.078, 3, 4.0),
    "glutamine": Compound(146.146, 5, 3.6),
    # Lumped feed amino acids CH1.9O0.5N0.25 (per C-mol).
    "amino_acids": Compound(25.43, 1, 4.15),
    # Biomass CH1.8O0.5N0.2 (Roels), 0.488 g C per g DCW.
    "biomass": Compound(24.63, 1, 4.2),
    # Protein CH1.58O0.31N0.27, 0.538 g C per g.
    "protein": Compound(22.34, 1, 4.15),
    "penicillin": Compound(334.39, 16, 4.625),
    "penicilloic_acid": Compound(352.4, 16, 4.625),
}
BIOMASS_CARBON_FRACTION_G_PER_G = (
    COMPOUNDS["biomass"].carbon_mol_per_g * CARBON_MOLAR_MASS_G_PER_MOL
)
PRODUCT_CARBON_FRACTION_G_PER_G = (
    COMPOUNDS["protein"].carbon_mol_per_g * CARBON_MOLAR_MASS_G_PER_MOL
)


@dataclass(frozen=True)
class FeedSolution:
    """Feed stock composition (g/L per compound) and density."""

    name: str
    composition: dict[str, float]
    density_kg_per_l: float = 1.1


@dataclass(frozen=True)
class ReactorConfig:
    """Vessel, actuator and controller settings for one run."""

    vessel_capacity_l: float
    initial_volume_l: float
    kla_max_1_per_h: float
    agitation_min_rpm: float
    agitation_max_rpm: float
    agitation_step_rpm: float
    airflow_min_vvm: float
    airflow_max_vvm: float
    o2_enrichment_max_fraction: float
    do_setpoint_percent: float
    temperature_c: float
    ph_setpoint: float
    buffer_capacity_mmol_per_l_ph: float
    base_molarity: float
    base_density_kg_per_l: float
    sample_volume_l: float
    evaporation_fraction_per_h: float = 0.0001
    acid_control: bool = False
    broth_density_kg_per_l: float = 1.02
    temperature_ramp_c_per_h: float = 12.0
    temperature_tau_h: float = 0.2
    do_kp: float = 0.001
    do_ki_per_h: float = 0.06
    do_output_rate_per_h: float = 0.3
    # Slower cascade unwinding than ramping (None = symmetric). A real cascade is often
    # held back on the way down so a short starvation gap does not throw away the
    # agitation and air it will need again a few minutes later.
    do_output_down_rate_per_h: float | None = None
    do_probe_tau_h: float = 0.1
    do_deadband_percent: float = 1.5
    ph_deadband: float = 0.02
    kla_agitation_exponent: float = 1.5
    kla_airflow_exponent: float = 0.5
    do_floor_percent: float = 0.4


@dataclass
class State:
    """Mutable reactor state; concentrations in g/L, volume in L.

    ``formed``, ``consumed`` and ``withdrawn`` are run totals per pool (``biomass``,
    ``product`` and each species) in grams, biomass in the family's amount unit.
    """

    time_h: float
    x: float
    species: dict[str, float]
    p: float
    v: float
    do_percent: float
    temp_c: float
    temp_command_c: float
    ph: float
    base_kg: float = 0.0
    base_l: float = 0.0
    agitation_rpm: float = 0.0
    airflow_vvm: float = 0.0
    o2_fraction: float = AIR_O2_FRACTION
    controller_u: float = 0.0
    controller_error: float = 0.0
    do_filtered: float = 100.0
    feed_kg: dict[str, float] = field(default_factory=dict)
    feed_l: dict[str, float] = field(default_factory=dict)
    delivered_kg: dict[str, float] = field(default_factory=dict)
    custom: dict[str, float] = field(default_factory=dict)
    sampled_l: float = 0.0
    sampled_carbon_mol: float = 0.0
    co2_mol: float = 0.0
    evaporated_l: float = 0.0
    maximum_volume_l: float = 0.0
    sample_count: int = 0
    formed: dict[str, float] = field(default_factory=dict)
    consumed: dict[str, float] = field(default_factory=dict)
    withdrawn: dict[str, float] = field(default_factory=dict)


@dataclass
class Rates:
    """Specific rates returned by a family for the current state.

    ``degradation`` is the part of a net ``production`` rate lost to breakdown. It changes
    no state; the species ledger adds it back to report gross formation and the loss.
    """

    mu: float = 0.0
    death: float = 0.0
    consumption: dict[str, float] = field(default_factory=dict)
    production: dict[str, float] = field(default_factory=dict)
    degradation: dict[str, float] = field(default_factory=dict)
    proton_mmol_per_l_h: float = 0.0
    custom: dict[str, float] = field(default_factory=dict)
    kla_factor: float = 1.0


@dataclass
class Context:
    """Per-step context handed to the family callbacks."""

    recipe: RunRecipe
    planned: dict[str, Any]
    calibration: dict[str, float]
    dt_h: float
    lag_factor: float
    o2_factor: float


class Family(Protocol):
    """Callbacks a family implements on top of the core."""

    product_compound: str
    biomass_g_per_unit: float
    biomass_amount_unit: str
    dead_species: str
    hidden_species: set[str]
    species_compounds: dict[str, str]

    def rates(self, state: State, ctx: Context) -> Rates:
        """Return specific rates for the current state."""

    def feeds(self, state: State, ctx: Context) -> dict[str, float]:
        """Return continuous feed rates (L/h) by feed name."""

    def boluses(self, state: State, ctx: Context) -> dict[str, float]:
        """Return bolus volumes (L) to add at this step."""

    def temperature_setpoint(self, time_h: float, ctx: Context) -> float:
        """Return the temperature setpoint at a time."""

    def columns(self, state: State, rates: Rates, ctx: Context) -> dict[str, float]:
        """Return family-specific row columns."""


@dataclass
class CoreResult:
    """Dense trajectory plus balances from one reactor integration."""

    rows: list[dict[str, float]]
    sample_times_h: list[float]
    balance: dict[str, Any]
    calibration: dict[str, float]
    recorded: dict[str, float]
    state: State


def ratkowsky_factor(
    temp_c: float,
    *,
    t_min: float,
    t_max: float,
    c: float,
    t_ref: float,
) -> float:
    """Return mu(T)/mu(T_ref) from the four-parameter Ratkowsky model."""

    def root(t: float) -> float:
        if t <= t_min or t >= t_max:
            return 0.0
        return (t - t_min) * (1.0 - math.exp(c * (t - t_max)))

    ref = root(t_ref)
    return (root(temp_c) / ref) ** 2 if ref > 0 else 0.0


def q10_factor(temp_c: float, *, t_ref: float, q10: float) -> float:
    """Return a Q10 rate factor relative to a reference temperature."""
    return q10 ** ((temp_c - t_ref) / 10.0)


def monod(substrate: float, mu_max: float, ks: float) -> float:
    """Return the Monod rate for a substrate concentration."""
    s = max(substrate, 0.0)
    return mu_max * s / (ks + s)


def haldane(substrate: float, mu_max: float, ks: float, ki: float) -> float:
    """Return the Haldane (substrate-inhibited) rate."""
    s = max(substrate, 0.0)
    return mu_max * s / (ks + s + s * s / ki)


def o2_saturation_mmol_per_l(temp_c: float, o2_fraction: float) -> float:
    """Return the dissolved O2 saturation for a gas phase O2 fraction."""
    # 0.235 mmol/L for air at 30 C, falling ~1.75 %/C (Henry's law temperature trend).
    # engineering judgement fitted to tabulated solubilities (0.21 at 37 C, 0.26 at 25 C)
    return 0.235 * math.exp(-0.0175 * (temp_c - 30.0)) * (o2_fraction / AIR_O2_FRACTION)


def compound_of(family: Any, species: str) -> Compound:
    """Return the compound behind a species name (families may alias, e.g. lysate)."""
    aliases = getattr(family, "species_compounds", {})
    return COMPOUNDS[aliases.get(species, species)]


def label_modifier(label: str, salt: str, spread: float) -> float:
    """Return a deterministic +-spread modifier for an unknown categorical label."""
    digest = 0
    for char in f"{salt}:{label}":
        digest = (digest * 131 + ord(char) + 7919) % 1_000_003
    # Fold so labels one code point apart do not land one part in a million apart.
    digest = (digest * 2_654_435_761) % 1_000_003
    return 1.0 + spread * (2.0 * (digest / 1_000_003) - 1.0)


def run_reactor(
    recipe: RunRecipe,
    family: Family,
    config: ReactorConfig,
    feeds: dict[str, FeedSolution],
    *,
    planned: dict[str, Any],
    rng: np.random.Generator,
    initial_species: dict[str, float],
    initial_biomass: float,
    initial_custom: dict[str, float],
    lag_h: float,
    sampling_profile: str,
    batch_end_h: float,
    event_times_h: tuple[float, ...] = (),
) -> CoreResult:
    """Integrate event-aligned physical substeps and return the dense trajectory.

    Current-state rates are held over each accepted interval and share the tightest
    available-mass or oxygen-supply bound.
    At coincident events, boluses precede withdrawal and then physiology.
    Harvest includes its scheduled sample, excludes new feed and bolus additions,
    and reports the last accepted interval rates without advancing physiology.
    """
    if config.vessel_capacity_l != recipe.scale_l:
        raise ValueError("Vessel capacity must equal recipe scale")
    if not 0.0 < config.initial_volume_l <= config.vessel_capacity_l:
        raise ValueError("Initial working volume must be positive and within vessel capacity")
    if config.evaporation_fraction_per_h < 0.0:
        raise ValueError("Evaporation rate must be nonnegative")
    calibration = {
        "temperature_offset_c": float(rng.normal(0.0, 0.12)),
        "feed_pump_factor": float(rng.normal(1.0, 0.04)),
        "inducer_factor": float(rng.normal(1.0, 0.03)),
        "inoculum_factor": float(rng.normal(1.0, 0.07)),
        "do_probe_offset_percent": float(rng.normal(0.0, 0.8)),
        "ph_probe_offset": float(rng.normal(0.0, 0.01)),
        "lag_factor": float(rng.normal(1.0, 0.15)),
    }
    sample_times = sample_schedule(
        recipe.seed, recipe.duration_h, sampling_profile, batch_end_h=batch_end_h
    )
    # Reevaluating coupled rates at this resolution resolves substrate/DO transients.
    substep_h = recipe.dt_h / 32.0
    # Numerically equal grid/event times must not create almost-zero physical steps.
    boundaries = {
        round(i * substep_h, 10): i * substep_h
        for i in range(math.ceil(recipe.duration_h / substep_h))
    }
    boundaries.update(
        {round(t, 10): t for t in (*sample_times, *event_times_h) if 0.0 <= t < recipe.duration_h}
    )
    boundaries[0.0] = 0.0
    boundaries[round(recipe.duration_h, 10)] = recipe.duration_h
    timeline = sorted(boundaries.values())
    lag_h = max(0.05, lag_h * calibration["lag_factor"])
    state = State(
        time_h=0.0,
        x=initial_biomass * calibration["inoculum_factor"],
        species=dict(initial_species),
        p=0.0,
        v=config.initial_volume_l,
        maximum_volume_l=config.initial_volume_l,
        do_percent=100.0,
        temp_c=config.temperature_c - calibration["temperature_offset_c"] - 0.3,
        temp_command_c=config.temperature_c,
        ph=config.ph_setpoint + 0.01,
        agitation_rpm=config.agitation_min_rpm,
        airflow_vvm=config.airflow_min_vvm,
        custom=dict(initial_custom),
    )
    for name in feeds:
        state.feed_kg[name] = 0.0
        state.feed_l[name] = 0.0
    initial_amounts = {name: conc * state.v for name, conc in _pools(state).items()}
    compound_x = COMPOUNDS["biomass"]
    compound_p = COMPOUNDS[family.product_compound]
    # Carbon input ledger (mol): initial pools plus every feed addition.
    input_carbon = state.x * family.biomass_g_per_unit * state.v * compound_x.carbon_mol_per_g
    for name, conc in state.species.items():
        input_carbon += conc * state.v * compound_of(family, name).carbon_mol_per_g
    fed_carbon = 0.0
    cstar_air = o2_saturation_mmol_per_l(state.temp_c, AIR_O2_FRACTION)
    do_mmol = cstar_air
    rows: list[dict[str, float]] = []
    sample_idx = 0
    temp_trace: list[tuple[float, float]] = []
    for idx, t in enumerate(timeline):
        dt = timeline[idx + 1] - t if idx + 1 < len(timeline) else 0.0
        state.time_h = t
        # Harvest excludes new boluses; earlier boluses enter the vessel before physiology.
        if dt > 0.0:
            boluses = family.boluses(state, _context(recipe, planned, calibration, dt, 0, 0))
            v_before_bolus = state.v
            v_after_bolus = v_before_bolus + sum(boluses.values())
            _check_volume(v_after_bolus, config, t)
            state.maximum_volume_l = max(state.maximum_volume_l, v_after_bolus)
            for name in state.species:
                state.species[name] *= v_before_bolus / v_after_bolus
            state.x *= v_before_bolus / v_after_bolus
            state.p *= v_before_bolus / v_after_bolus
            for fname, added_l in boluses.items():
                solution = feeds[fname]
                state.feed_l[fname] += added_l
                state.feed_kg[fname] += added_l * solution.density_kg_per_l
                for name, conc in solution.composition.items():
                    state.species[name] = (
                        state.species.get(name, 0.0) + conc * added_l / v_after_bolus
                    )
                    state.delivered_kg[name] = (
                        state.delivered_kg.get(name, 0.0) + conc * added_l / 1000
                    )
                    fed_carbon += conc * added_l * compound_of(family, name).carbon_mol_per_g
            state.v = v_after_bolus
        while sample_idx < len(sample_times) and sample_times[sample_idx] <= t + 1e-9:
            if t > 0.0:
                removed = min(config.sample_volume_l, 0.02 * state.v)
                carbon_conc = state.x * family.biomass_g_per_unit * compound_x.carbon_mol_per_g
                carbon_conc += state.p * compound_p.carbon_mol_per_g
                for name, conc in state.species.items():
                    carbon_conc += conc * compound_of(family, name).carbon_mol_per_g
                state.sampled_carbon_mol += removed * carbon_conc
                for name, conc in _pools(state).items():
                    _add(state.withdrawn, name, conc * removed)
                state.sampled_l += removed
                state.v -= removed
                state.sample_count += 1
            sample_idx += 1
        # --- temperature: ramped command, first-order vessel response, run offset ---
        setpoint = family.temperature_setpoint(t, _context(recipe, planned, calibration, dt, 0, 0))
        max_move = config.temperature_ramp_c_per_h * dt
        state.temp_command_c += max(-max_move, min(max_move, setpoint - state.temp_command_c))
        target = state.temp_command_c - calibration["temperature_offset_c"]
        state.temp_c += (target - state.temp_c) * (1.0 - math.exp(-dt / config.temperature_tau_h))
        cstar_air = o2_saturation_mmol_per_l(state.temp_c, AIR_O2_FRACTION)
        cstar = o2_saturation_mmol_per_l(state.temp_c, state.o2_fraction)
        do_percent = 100.0 * do_mmol / cstar_air
        state.do_percent = do_percent
        lag_factor = 1.0 - math.exp(-((t / lag_h) ** 2))
        o2_factor = do_percent / (0.8 + do_percent)
        ctx = _context(recipe, planned, calibration, dt, lag_factor, o2_factor)
        if dt > 0.0:
            rates = family.rates(state, ctx)
        # --- feeds (pump calibration applies to every continuous feed) ---
        feed_rates = {
            name: rate * calibration["feed_pump_factor"]
            for name, rate in (family.feeds(state, ctx) if dt > 0.0 else {}).items()
        }
        # --- substrate availability limits every rate proportionally ---
        # The harvest row retains the last accepted rates without another physiology call.
        if dt > 0.0:
            limit = 1.0
            for name, cons in rates.consumption.items():
                net = cons - rates.production.get(name, 0.0)
                if net <= 0.0:
                    continue
                inflow_g = sum(
                    feed_rates.get(fname, 0.0) * feeds[fname].composition.get(name, 0.0) * dt
                    for fname in feeds
                )
                conc = state.species.get(name, 0.0)
                available_g = conc * state.v + inflow_g
                needed_g = net * state.v * dt
                if needed_g > available_g:
                    limit = min(limit, max(available_g, 0.0) / needed_g)
            # --- carbon and electron balances give CER and the OUR demand ---
            cer_mol, our_mol = _gas_rates(rates, state, family, compound_x, compound_p)
            if cer_mol < -1e-9 or our_mol < -1e-9:
                raise RuntimeError(
                    f"{type(family).__name__}: carbon or electron balance went negative at "
                    f"{t:.2f} h (CER {cer_mol:.3e}, OUR {our_mol:.3e} mol/L/h)"
                )
            viscosity_factor = rates.kla_factor
            kla = _kla(config, state, viscosity_factor)
            gas_supply_mmol = (
                state.airflow_vvm * GAS_MOL_PER_L_PER_H_PER_VVM * state.o2_fraction * 1000.0
            )
            floor_mmol = cstar_air * config.do_floor_percent / 100.0
            our_cap = min(kla * max(cstar - floor_mmol, 0.0), 0.85 * gas_supply_mmol)
            our_demand = our_mol * 1000.0 * limit
            if our_demand > our_cap and our_demand > 0.0:
                limit *= our_cap / our_demand
            mu = rates.mu * limit
            consumption = {k: v * limit for k, v in rates.consumption.items()}
            production = {k: v * limit for k, v in rates.production.items()}
            degradation = {k: v * limit for k, v in rates.degradation.items()}
            cer = cer_mol * 1000.0 * limit
            our = our_mol * 1000.0 * limit
            proton = rates.proton_mmol_per_l_h * limit
        # --- off-gas from an inert balance ---
        n_in = state.airflow_vvm * GAS_MOL_PER_L_PER_H_PER_VVM
        inert = n_in * (1.0 - state.o2_fraction - AIR_CO2_FRACTION)
        o2_out = max(n_in * state.o2_fraction - our / 1000.0, 0.0)
        co2_out = n_in * AIR_CO2_FRACTION + cer / 1000.0
        n_out = inert + o2_out + co2_out
        y_o2 = round(o2_out / n_out, 4) if n_out > 0 else state.o2_fraction
        y_co2 = round(co2_out / n_out, 4) if n_out > 0 else AIR_CO2_FRACTION
        # --- pH: proton load against buffer capacity, base pulses, optional acid ---
        state.ph -= proton * dt / config.buffer_capacity_mmol_per_l_ph
        base_dose_mmol_l = 0.0
        measured_ph = state.ph + calibration["ph_probe_offset"]
        if dt > 0.0 and measured_ph < config.ph_setpoint - config.ph_deadband:
            base_dose_mmol_l = config.buffer_capacity_mmol_per_l_ph * (
                config.ph_setpoint + 0.6 * config.ph_deadband - measured_ph
            )
            state.ph += base_dose_mmol_l / config.buffer_capacity_mmol_per_l_ph
        if (
            dt > 0.0
            and config.acid_control
            and measured_ph > config.ph_setpoint + 2.0 * config.ph_deadband
        ):
            state.ph -= min(0.03, measured_ph - config.ph_setpoint - config.ph_deadband)
        base_l = base_dose_mmol_l * state.v / 1000.0 / config.base_molarity
        state.base_l += base_l
        state.base_kg += base_l * config.base_density_kg_per_l
        # --- row at time t ---
        hidden_carbon = sum(
            state.species.get(name, 0.0) * state.v * compound_of(family, name).carbon_mol_per_g
            for name in family.hidden_species
        )
        row: dict[str, float] = {
            "Time (h)": t,
            "DO (%)": do_percent + calibration["do_probe_offset_percent"],
            "Temperature (C)": state.temp_c + calibration["temperature_offset_c"],
            "pH": state.ph + calibration["ph_probe_offset"],
            "Agitation (RPM)": state.agitation_rpm,
            "Base Weight (kg)": state.base_kg,
            "Vessel Weight (kg)": state.v * config.broth_density_kg_per_l,
            "Vessel Volume (L)": state.v,
            "Feed Delivered (kg)": sum(state.feed_kg.values()),
            "OUR (mmol/L*hr)": our,
            "CER (mmol/L*hr)": cer,
            "O2 (%)": y_o2 * 100.0,
            "CO2 (%)": y_co2 * 100.0,
            "Airflow (vvm)": state.airflow_vvm,
            "Inlet O2 Fraction": state.o2_fraction,
            "kLa (1/h)": kla,
            "Byproduct Carbon (mol)": hidden_carbon,
            "Sampled Carbon (mol)": state.sampled_carbon_mol,
            "Sampled Volume (L)": state.sampled_l,
            "Specific Growth Rate (1/h)": mu,
        }
        row.update(family.columns(state, rates, ctx))
        rows.append(row)
        temp_trace.append((t, row["Temperature (C)"]))
        if dt == 0.0:
            break
        # --- state update on masses so volume changes keep balances exact ---
        v_old = state.v
        masses = {name: conc * v_old for name, conc in state.species.items()}
        x_mass = state.x * v_old
        p_mass = state.p * v_old
        dead_mass = masses.get(family.dead_species, 0.0)
        x_gain = mu * state.x * v_old * dt
        x_loss = rates.death * state.x * v_old * dt
        x_mass += x_gain - x_loss
        dead_formed = x_loss * family.biomass_g_per_unit
        masses[family.dead_species] = dead_mass + dead_formed
        _add(state.formed, "biomass", x_gain)
        _add(state.consumed, "biomass", x_loss)
        _add(state.formed, family.dead_species, dead_formed)
        for name, rate in consumption.items():
            amount = rate * v_old * dt
            masses[name] = masses.get(name, 0.0) - amount
            _add(state.consumed, name, amount)
        for name, rate in production.items():
            amount = rate * v_old * dt
            if name == "product":
                p_mass += amount
            else:
                masses[name] = masses.get(name, 0.0) + amount
            lost = degradation.get(name, 0.0) * v_old * dt
            _add(state.formed, name, amount + lost)
            _add(state.consumed, name, lost)
        for name, rate in rates.custom.items():
            state.custom[name] = state.custom.get(name, 0.0) + rate * dt
        v_new = v_old + base_l
        for fname, solution in feeds.items():
            added_l = feed_rates.get(fname, 0.0) * dt
            if added_l <= 0.0:
                continue
            v_new += added_l
            state.feed_l[fname] += added_l
            state.feed_kg[fname] += added_l * solution.density_kg_per_l
            for name, conc in solution.composition.items():
                masses[name] = masses.get(name, 0.0) + conc * added_l
                state.delivered_kg[name] = state.delivered_kg.get(name, 0.0) + conc * added_l / 1000
                fed_carbon += conc * added_l * compound_of(family, name).carbon_mol_per_g
        _check_volume(v_new, config, t + dt)
        state.maximum_volume_l = max(state.maximum_volume_l, v_new)
        evaporated_l = v_old * config.evaporation_fraction_per_h * dt
        v_new -= evaporated_l
        _check_volume(v_new, config, t + dt)
        state.evaporated_l += evaporated_l
        for name, mass in masses.items():
            if mass < -1e-6:
                raise RuntimeError(
                    f"{type(family).__name__}: species {name!r} went negative at {t:.2f} h"
                )
            state.species[name] = max(mass, 0.0) / v_new
        state.x = max(x_mass, 0.0) / v_new
        state.p = max(p_mass, 0.0) / v_new
        state.v = v_new
        state.co2_mol += cer * v_old * dt / 1000.0
        # --- dissolved oxygen: exact solution for constant OUR over the step ---
        steady = cstar - our / max(kla, 1e-9)
        do_mmol = steady + (do_mmol - steady) * math.exp(-kla * dt)
        do_mmol = max(do_mmol, floor_mmol * 0.5)
        # --- DO cascade controller (PI, velocity form) acting on next step's actuators ---
        measured = 100.0 * do_mmol / cstar_air + calibration["do_probe_offset_percent"]
        state.do_filtered += (measured - state.do_filtered) * (
            1.0 - math.exp(-dt / config.do_probe_tau_h)
        )
        error = config.do_setpoint_percent - state.do_filtered
        if abs(error) < config.do_deadband_percent:
            error = 0.0
        delta = config.do_kp * (error - state.controller_error) + config.do_ki_per_h * error * dt
        max_delta_up = config.do_output_rate_per_h * dt
        down_rate = config.do_output_down_rate_per_h
        # The down-rate limit holds agitation and air through a starvation gap; enriched
        # O2 is shed as fast as the PI asks, or DO would sit far above air saturation.
        max_delta_down = (
            config.do_output_rate_per_h if down_rate is None else down_rate
        ) * dt + max(state.controller_u - O2_ENRICHMENT_START_U, 0.0)
        delta = max(-max_delta_down, min(max_delta_up, delta))
        state.controller_u = max(0.0, min(1.0, state.controller_u + delta))
        state.controller_error = error
        _apply_cascade(config, state)
    balance = _balance(
        rows,
        state,
        family,
        input_carbon=input_carbon + fed_carbon,
        config=config,
        feeds=feeds,
    )
    balance["species_ledger"] = _species_ledger(state, family, initial_amounts)
    recorded = _recorded_core(rows, temp_trace, config, planned, recipe)
    return CoreResult(
        rows=rows,
        sample_times_h=sample_times,
        balance=balance,
        calibration=calibration,
        recorded=recorded,
        state=state,
    )


def _check_volume(volume_l: float, config: ReactorConfig, time_h: float) -> None:
    if not 0.0 < volume_l <= config.vessel_capacity_l:
        raise ValueError(
            f"Volume {volume_l:.6g} L must be positive and within vessel capacity "
            f"{config.vessel_capacity_l:.6g} L at {time_h:.6g} h"
        )


def _pools(state: State) -> dict[str, float]:
    return {"biomass": state.x, "product": state.p, **state.species}


def _add(totals: dict[str, float], name: str, amount: float) -> None:
    totals[name] = totals.get(name, 0.0) + amount


def _species_ledger(
    state: State, family: Family, initial_amounts: dict[str, float]
) -> dict[str, dict[str, float]]:
    """Return each pool's run amounts: inventory at start and end, and what moved it.

    Formed and consumed are the integrated rates, delivered is every feed and bolus
    addition and withdrawn is what samples removed, so per pool
    formed - consumed = final - initial - delivered + withdrawn.
    """
    final_amounts = {name: conc * state.v for name, conc in _pools(state).items()}
    if family.product_compound in state.species:
        del final_amounts["product"]
    ledger: dict[str, dict[str, float]] = {}
    for name, final in sorted(final_amounts.items()):
        unit = family.biomass_amount_unit if name == "biomass" else "g"
        amounts = {
            "initial": initial_amounts.get(name, 0.0),
            "formed": state.formed.get(name, 0.0),
            "consumed": state.consumed.get(name, 0.0),
            "delivered": state.delivered_kg.get(name, 0.0) * 1000.0,
            "withdrawn": state.withdrawn.get(name, 0.0),
            "final": final,
        }
        ledger[name] = {f"{term}_{unit}": _significant(value) for term, value in amounts.items()}
    return ledger


def _significant(value: float) -> float:
    # Significant digits, not decimals: milligram pools sit beside kilograms of glucose.
    return float(f"{value:.10g}")


def biomass_yields(
    ledger: dict[str, dict[str, float]], carbon_sources: tuple[str, ...], unit: str = "g"
) -> dict[str, float]:
    """Return biomass formed, gross and net of death, per gram of carbon source consumed."""
    consumed = sum(ledger[name]["consumed_g"] for name in carbon_sources)
    formed = ledger["biomass"][f"formed_{unit}"]
    lost = ledger["biomass"][f"consumed_{unit}"]
    return {
        f"Yxs_formed_{unit}_per_g": round(formed / consumed, 4),
        f"Yxs_net_{unit}_per_g": round((formed - lost) / consumed, 4),
    }


def _context(recipe, planned, calibration, dt, lag_factor, o2_factor) -> Context:
    return Context(
        recipe=recipe,
        planned=planned,
        calibration=calibration,
        dt_h=dt,
        lag_factor=lag_factor,
        o2_factor=o2_factor,
    )


def _gas_rates(rates: Rates, state: State, family: Family, cx: Compound, cp: Compound):
    carbon_in = 0.0
    electrons_in = 0.0
    for name, rate in rates.consumption.items():
        compound = compound_of(family, name)
        carbon_in += rate * compound.carbon_mol_per_g
        electrons_in += rate * compound.carbon_mol_per_g * compound.degree_of_reduction
    biomass_c = rates.mu * state.x * family.biomass_g_per_unit * cx.carbon_mol_per_g
    carbon_out = biomass_c
    electrons_out = biomass_c * cx.degree_of_reduction
    for name, rate in rates.production.items():
        compound = cp if name == "product" else compound_of(family, name)
        carbon_out += rate * compound.carbon_mol_per_g
        electrons_out += rate * compound.carbon_mol_per_g * compound.degree_of_reduction
    cer_mol = carbon_in - carbon_out
    our_mol = (electrons_in - electrons_out) / 4.0
    return cer_mol, our_mol


def _kla(config: ReactorConfig, state: State, viscosity_factor: float) -> float:
    agitation_ratio = state.agitation_rpm / config.agitation_max_rpm
    agitation_term = agitation_ratio**config.kla_agitation_exponent
    airflow_term = (state.airflow_vvm / config.airflow_max_vvm) ** config.kla_airflow_exponent
    return max(config.kla_max_1_per_h * agitation_term * airflow_term * viscosity_factor, 0.5)


def _apply_cascade(config: ReactorConfig, state: State) -> None:
    """Map the controller output onto agitation steps, airflow, then O2 enrichment.

    When the agitation range is not a whole number of steps, the last step up to the
    maximum is shorter: the motor never runs above its configured maximum.
    """
    u = state.controller_u
    span = config.agitation_max_rpm - config.agitation_min_rpm
    target = config.agitation_min_rpm + span * min(u, 0.5) / 0.5
    steps = round((target - config.agitation_min_rpm) / config.agitation_step_rpm)
    state.agitation_rpm = min(
        config.agitation_min_rpm + steps * config.agitation_step_rpm, config.agitation_max_rpm
    )
    air_span = config.airflow_max_vvm - config.airflow_min_vvm
    air_u = max(0.0, min(u - 0.5, 0.3)) / 0.3
    state.airflow_vvm = round((config.airflow_min_vvm + air_span * air_u) / 0.01) * 0.01
    o2_u = max(0.0, u - O2_ENRICHMENT_START_U) / (1.0 - O2_ENRICHMENT_START_U)
    enrichment = AIR_O2_FRACTION + (config.o2_enrichment_max_fraction - AIR_O2_FRACTION) * o2_u
    state.o2_fraction = round(enrichment / 0.002) * 0.002


def _balance(rows, state, family, *, input_carbon, config, feeds) -> dict[str, Any]:
    cx = COMPOUNDS["biomass"]
    cp = COMPOUNDS[family.product_compound]
    residual = {
        name: conc * state.v * compound_of(family, name).carbon_mol_per_g
        for name, conc in state.species.items()
    }
    biomass_c = state.x * family.biomass_g_per_unit * state.v * cx.carbon_mol_per_g
    product_c = state.p * state.v * cp.carbon_mol_per_g
    accounted = (
        sum(residual.values()) + biomass_c + product_c + state.co2_mol + state.sampled_carbon_mol
    )
    closure = abs(input_carbon - accounted) / max(input_carbon, 1e-9)
    expected_volume = (
        config.initial_volume_l
        + sum(state.feed_l.values())
        + state.base_l
        - state.sampled_l
        - state.evaporated_l
    )
    gas_closure = _gas_closure(rows)
    return {
        "vessel_capacity_l": config.vessel_capacity_l,
        "initial_working_volume_l": config.initial_volume_l,
        "maximum_working_volume_l": state.maximum_volume_l,
        "evaporated_volume_l": state.evaporated_l,
        "evaporation_fraction_per_h": config.evaporation_fraction_per_h,
        "evaporation_model": "engineering estimate; solvent-only fractional loss per hour",
        "sampled_volume_provenance": "cumulative physical withdrawal ledger; no sensor noise",
        "carbon_closure_fraction": round(closure, 5),
        "gas_closure_fraction": round(gas_closure, 5),
        "volume_closure_l": round(abs(expected_volume - state.v), 6),
        "carbon_input_mol": round(input_carbon, 5),
        "carbon_biomass_mol": round(biomass_c, 5),
        "carbon_product_mol": round(product_c, 5),
        "carbon_co2_mol": round(state.co2_mol, 5),
        "carbon_sampled_mol": round(state.sampled_carbon_mol, 5),
        "carbon_residual_mol": {k: round(v, 5) for k, v in residual.items()},
        "sampled_volume_l": round(state.sampled_l, 5),
        "base_volume_l": round(state.base_l, 5),
    }


def _gas_closure(rows: list[dict[str, float]]) -> float:
    """Return the worst relative OUR/CER reconstruction residual from rounded off-gas."""
    worst = 0.0
    for row in rows:
        if row["OUR (mmol/L*hr)"] < 5.0:
            continue
        n_in = row["Airflow (vvm)"] * GAS_MOL_PER_L_PER_H_PER_VVM
        y_o2_in = row["Inlet O2 Fraction"]
        y_o2 = row["O2 (%)"] / 100.0
        y_co2 = row["CO2 (%)"] / 100.0
        inert = n_in * (1.0 - y_o2_in - AIR_CO2_FRACTION)
        n_out = inert / max(1.0 - y_o2 - y_co2, 1e-9)
        our = (n_in * y_o2_in - n_out * y_o2) * 1000.0
        cer = (n_out * y_co2 - n_in * AIR_CO2_FRACTION) * 1000.0
        worst = max(
            worst,
            abs(our - row["OUR (mmol/L*hr)"]) / row["OUR (mmol/L*hr)"],
            abs(cer - row["CER (mmol/L*hr)"]) / max(row["CER (mmol/L*hr)"], 1e-9),
        )
    return worst


def _recorded_core(rows, temp_trace, config, planned, recipe) -> dict[str, float]:
    shift_h = planned.get("temperature_shift_h")
    growth_window = [temp for t, temp in temp_trace if shift_h is None or t < shift_h]
    production_window = [temp for t, temp in temp_trace if shift_h is not None and t >= shift_h]
    recorded: dict[str, float] = {
        "temperature_c": round(float(np.mean(growth_window)), 2),
        "ph_setpoint": round(float(np.mean([row["pH"] for row in rows])), 3),
        "do_setpoint_percent": round(
            float(np.mean([row["DO (%)"] for row in rows if row["Time (h)"] > 2.0])), 1
        ),
    }
    if production_window:
        recorded["production_temperature_c"] = round(float(np.mean(production_window)), 2)
        recorded["temperature_shift_h"] = round(float(shift_h), 2)
    return recorded


def fit_exponential_phase(
    times: list[float],
    biomass: list[float],
    *,
    min_points: int = 4,
    max_time_h: float | None = None,
    r2_target: float = 0.99,
) -> dict[str, float]:
    """Return the longest log-linear window meeting the R^2 target (or the best fit)."""
    points = [
        (t, math.log(x))
        for t, x in zip(times, biomass, strict=True)
        if x > 0.0 and (max_time_h is None or t <= max_time_h)
    ]
    best: dict[str, float] = {
        "mu_1_per_h": 0.0,
        "doubling_time_h": 0.0,
        "r2": 0.0,
        "start_h": 0.0,
        "end_h": 0.0,
        "points": 0,
    }
    for start in range(len(points)):
        for end in range(start + min_points, len(points) + 1):
            # A qualifying window outranks every shorter window, regardless of R².
            if best["r2"] >= r2_target and end - start < best["points"]:
                continue
            window = points[start:end]
            xs = np.array([p[0] for p in window])
            ys = np.array([p[1] for p in window])
            slope, intercept = np.polyfit(xs, ys, 1)
            if slope <= 0:
                continue
            pred = slope * xs + intercept
            ss_res = float(np.sum((ys - pred) ** 2))
            ss_tot = float(np.sum((ys - ys.mean()) ** 2))
            r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
            candidate_key = (r2 >= r2_target, len(window) if r2 >= r2_target else 0, r2)
            best_ok = best["r2"] >= r2_target
            best_key = (best_ok, best["points"] if best_ok else 0, best["r2"])
            if candidate_key > best_key:
                best = {
                    "mu_1_per_h": float(slope),
                    "doubling_time_h": math.log(2.0) / float(slope),
                    "r2": r2,
                    "start_h": float(xs[0]),
                    "end_h": float(xs[-1]),
                    "points": len(window),
                }
    return best


def window_mean(rows: list[dict[str, float]], key: str, start_h: float, end_h: float) -> float:
    """Return the mean of a column between two times."""
    values = [row[key] for row in rows if start_h <= row["Time (h)"] <= end_h]
    return float(np.mean(values)) if values else 0.0


def rq_series(rows: list[dict[str, float]]) -> list[tuple[float, float]]:
    """Return (time, RQ) where OUR is large enough to be meaningful."""
    return [
        (row["Time (h)"], row["CER (mmol/L*hr)"] / row["OUR (mmol/L*hr)"])
        for row in rows
        if row["OUR (mmol/L*hr)"] > 2.0
    ]


def clean_trajectory_carbon_audit(
    rows: list[dict[str, float]],
    *,
    substrate_columns: dict[str, str],
    delivered_columns: dict[str, str],
    biomass_column: str,
    biomass_g_per_unit: float,
    product_column: str,
    product_compound: str,
) -> dict[str, float]:
    """Recompute carbon closure from clean trajectory columns before observation noise.

    ``substrate_columns`` maps a concentration column (g/L) to its compound and covers every
    dissolved carbon species with a column; ``delivered_columns`` maps cumulative delivered
    mass columns (kg) to compounds. Pools without a column are read from the
    ``Byproduct Carbon (mol)`` field, and carbon leaving in samples from ``Sampled Carbon (mol)``.
    """
    first = rows[0]
    final = rows[-1]
    for column in ("Byproduct Carbon (mol)", "Sampled Carbon (mol)"):
        if column not in final:
            raise RuntimeError(
                f"Carbon audit expected a {column!r} trajectory field; "
                "the emitted clean simulation did not include it."
            )
    cx = COMPOUNDS["biomass"]
    cp = COMPOUNDS[product_compound]
    input_carbon = 0.0
    residual = 0.0
    for column, compound in substrate_columns.items():
        per_g = COMPOUNDS[compound].carbon_mol_per_g
        input_carbon += first[column] * first["Vessel Volume (L)"] * per_g
        residual += final[column] * final["Vessel Volume (L)"] * per_g
    for column, compound in delivered_columns.items():
        input_carbon += final[column] * 1000.0 * COMPOUNDS[compound].carbon_mol_per_g
    initial_biomass = first[biomass_column] * biomass_g_per_unit * first["Vessel Volume (L)"]
    input_carbon += initial_biomass * cx.carbon_mol_per_g
    final_biomass = final[biomass_column] * biomass_g_per_unit * final["Vessel Volume (L)"]
    biomass_c = final_biomass * cx.carbon_mol_per_g
    product_c = final[product_column] * final["Vessel Volume (L)"] * cp.carbon_mol_per_g
    offgas = 0.0
    for previous, current in pairwise(rows):
        dt_h = current["Time (h)"] - previous["Time (h)"]
        offgas += previous["CER (mmol/L*hr)"] * previous["Vessel Volume (L)"] * dt_h / 1000.0
    byproduct_c = final["Byproduct Carbon (mol)"]
    sampled_c = final["Sampled Carbon (mol)"]
    accounted = residual + biomass_c + product_c + offgas + byproduct_c + sampled_c
    return {
        "input_carbon_mol": input_carbon,
        "residual_substrate_carbon_mol": residual,
        "biomass_carbon_mol": biomass_c,
        "product_carbon_mol": product_c,
        "offgas_co2_carbon_mol": offgas,
        "byproduct_carbon_mol": byproduct_c,
        "sampled_carbon_mol": sampled_c,
        "accounted_carbon_mol": accounted,
        "closure_fraction": abs(input_carbon - accounted) / max(input_carbon, 1e-9),
    }


def resolve_planned(recipe: RunRecipe, defaults: dict[str, Any]) -> dict[str, Any]:
    """Merge family defaults with the recipe's planned-condition fields."""
    planned = dict(defaults)
    for key in defaults:
        value = getattr(recipe, key, None)
        if value is not None:
            planned[key] = value
    return planned


def scale_tier(scale_l: float) -> dict[str, Any]:
    """Return kLa ceiling, agitation range/step, O2 enrichment and sample volume by scale.

    kLa ceilings and agitation ranges are engineering judgement for geometrically similar
    stirred tanks (no open source per docs/synthetic-corpus-sources.md); larger vessels reach
    lower kLa, use coarser agitation steps and less O2 enrichment.
    """
    if scale_l <= 5.0:
        agitation, kla_max, o2_max, sample_l = (300.0, 1200.0, 20.0), 450.0, 0.6, 0.008
    elif scale_l <= 50.0:
        agitation, kla_max, o2_max, sample_l = (200.0, 800.0, 10.0), 400.0, 0.5, 0.015
    elif scale_l <= 500.0:
        agitation, kla_max, o2_max, sample_l = (100.0, 400.0, 5.0), 320.0, 0.45, 0.03
    else:
        agitation, kla_max, o2_max, sample_l = (60.0, 200.0, 2.0), 260.0, 0.4, 0.05
    return {"kla_max": kla_max, "agitation": agitation, "o2_max": o2_max, "sample_l": sample_l}


def microbial_reactor_config(
    scale_l: float, planned: dict[str, Any], **overrides: Any
) -> ReactorConfig:
    """Return stirred-tank settings for a microbial process at a nominal scale."""
    tier = scale_tier(scale_l)
    settings: dict[str, Any] = {
        "vessel_capacity_l": scale_l,
        "initial_volume_l": 0.6 * scale_l,
        "kla_max_1_per_h": tier["kla_max"],
        "agitation_min_rpm": tier["agitation"][0],
        "agitation_max_rpm": tier["agitation"][1],
        "agitation_step_rpm": tier["agitation"][2],
        "airflow_min_vvm": 0.5,
        "airflow_max_vvm": 1.5,
        "o2_enrichment_max_fraction": tier["o2_max"],
        "do_setpoint_percent": planned["do_setpoint_percent"],
        "temperature_c": planned["temperature_c"],
        "ph_setpoint": planned["ph_setpoint"],
        "buffer_capacity_mmol_per_l_ph": 25.0,
        "base_molarity": 13.4,  # 25 % w/w ammonia
        "base_density_kg_per_l": 0.91,
        "sample_volume_l": tier["sample_l"],
    }
    settings.update(overrides)
    return ReactorConfig(**settings)


def reporting_grid_rows(rows: list[dict[str, float]], interval_h: float) -> list[dict[str, float]]:
    """Select existing rows at physical reporting-grid multiples for growth fitting."""
    return [
        row
        for row in rows
        if math.isclose(
            row["Time (h)"],
            round(row["Time (h)"] / interval_h) * interval_h,
            rel_tol=0.0,
            abs_tol=1e-9,
        )
    ]
