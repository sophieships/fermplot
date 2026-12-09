"""Hand-built runs and gas forms for closure and calibrated biomass tests."""

from itertools import product
from uuid import UUID

from app.core.composition import FormulaKind, molar_mass, read_formula
from app.schemas.balance_roles import MetricIdentity, SpeciesIdentity
from app.schemas.balance_specs import ScientificSpecV2, entry_key
from app.services.balance.evaluator import evaluate_balance_spec
from app.services.balance.kernel import GasForm, GasTotals, Series
from app.services.scientific_methods import Observation, ResolvedAcquisition, RunEvaluationInput
from scripts.analysis_scoring import columns
from scripts.analysis_scoring.corpus import CorpusRun, Readings
from tests.scientific_balance_fixtures import vessel_facts

RUN, ACQUISITION, VOLUME = (UUID(int=index) for index in range(1, 4))
SIX_PLACES = 5e-7
FORMULAS = {
    "glucose": read_formula("C6H12O6", FormulaKind.MOLECULAR),
    "ethanol": read_formula("C2H6O", FormulaKind.MOLECULAR),
    "biomass": read_formula("CH1.8O0.5N0.2", FormulaKind.EMPIRICAL),
    "ammonium": read_formula("NH4", FormulaKind.MOLECULAR, charge=1),
    "carbon_dioxide": read_formula("CO2", FormulaKind.MOLECULAR),
    "oxygen": read_formula("O2", FormulaKind.MOLECULAR),
}
SPECIES = {code: SpeciesIdentity(formula, "not_known") for code, formula in FORMULAS.items()}
KINDS = {
    "concentration": "concentration",
    "delivered": "cumulative_amount_delivered",
    "removed": "cumulative_amount_removed",
}
METRICS = {pair: UUID(int=100 + index) for index, pair in enumerate(product(FORMULAS, KINDS))}
GAS_KINDS = {
    "air": ("inlet_gas_flow", None),
    "air_setpoint": ("inlet_gas_flow_setpoint", None),
    "off_gas": ("outlet_gas_flow", None),
    "o2_out": ("outlet_gas_fraction", "oxygen"),
    "co2_out": ("outlet_gas_fraction", "carbon_dioxide"),
    "o2_total": ("cumulative_net_gas_exchange", "oxygen"),
    "co2_total": ("cumulative_net_gas_exchange", "carbon_dioxide"),
    "our": ("volumetric_consumption_rate", "oxygen"),
    "cer": ("volumetric_evolution_rate", "carbon_dioxide"),
}
GAS_METRICS = {name: UUID(int=200 + index) for index, name in enumerate(GAS_KINDS)}
IDENTITIES = (
    {VOLUME: MetricIdentity("volume", None)}
    | {metric: MetricIdentity(KINDS[role], code) for (code, role), metric in METRICS.items()}
    | {
        GAS_METRICS[name]: MetricIdentity(
            *kind, canonical_symbol="mol/h" if name in {"air", "air_setpoint", "off_gas"} else None
        )
        for name, kind in GAS_KINDS.items()
    }
)
LITRE = [(0, 1.0), (5, 1.0), (10, 1.0)]
RUN_GAS_TOTALS = GasTotals(
    form=GasForm.TOTALS,
    outlet_flow_method=None,
    inert_gas=None,
    setpoint_lines=(),
    net_oxygen_uptake_g=Series((0, 10), (0, 20)),
    net_carbon_dioxide_release_g=Series((0, 10), (0, 30)),
    oxygen_given_back=(),
    carbon_dioxide_taken_up=(),
)


def grams(code, moles):
    return moles * molar_mass(FORMULAS[code])


def counter(code, moles):
    return [(0, 0.0), (5, grams(code, moles / 2)), (10, grams(code, moles))]


GLUCOSE_FED = {"concentration": [(0, 0.0), (10, 0.0)], "delivered": counter("glucose", 1.0)}
ANAEROBIC = {
    "glucose": GLUCOSE_FED,
    "ethanol": {"concentration": [(0, 0.0), (10, grams("ethanol", 1.8))]},
    "biomass": {"concentration": [(0, 0.0), (10, grams("biomass", 0.5))]},
}
CARBON_DIOXIDE = {"carbon_dioxide": {"removed": counter("carbon_dioxide", 1.8)}}
NITROGEN = {
    "ammonium": {"concentration": [(0, 0.0), (10, 0.0)], "delivered": counter("ammonium", 0.1)},
    "biomass": {"concentration": [(0, 0.0), (10, grams("biomass", 0.475))]},
}


def run_input(points):
    return RunEvaluationInput(
        run_id=RUN,
        acquisition=ResolvedAcquisition(ACQUISITION),
        values_unit_id=VOLUME,
        observations=[
            Observation(
                origin_id=str(index),
                acquisition_id=ACQUISITION,
                quality="good",
                value=value,
                time_hours=time,
            )
            for index, (time, value) in enumerate(points)
        ],
    )


def metric_ref(metric):
    return {"metric_id": str(metric), "source_kind": "measurements"}


def constant_series(value):
    return [(time, value) for time, _ in LITRE]


def composition_gas(fraction_basis="dry", flow="air", off_gas=None):
    line = {
        "flow": metric_ref(GAS_METRICS[flow]),
        "flow_basis": "dry",
        "fraction_basis": "dry",
        "oxygen": {"constant": 0.2095},
        "carbon_dioxide": {"constant": 0.0},
        "inert": None,
        "water": None,
    }
    outlet = {
        "fraction_basis": fraction_basis,
        "oxygen": metric_ref(GAS_METRICS["o2_out"]),
        "carbon_dioxide": metric_ref(GAS_METRICS["co2_out"]),
        "inert": None,
        "water": None,
        "flow": {"flow": metric_ref(GAS_METRICS["off_gas"]), "basis": "dry"},
    }
    return {"form": "composition", "lines": {"air": line}, "outlet": outlet}, {
        "gas.lines.air.flow": constant_series(1.0),
        "gas.outlet.oxygen": constant_series(0.2095),
        "gas.outlet.carbon_dioxide": constant_series(0.18),
        "gas.outlet.flow": off_gas or constant_series(1.0),
    }


def _exchange(form, field, declared, **parts):
    gas, series = {"form": form}, {}
    for exchange, (metric, sign, points) in parts.items():
        gas[exchange] = {field: metric_ref(GAS_METRICS[metric]), "sign": sign} | declared
        series[f"gas.{exchange}.{field}"] = points
    return gas, series


TOTALS = _exchange(
    "totals",
    "total",
    {},
    oxygen_uptake=("o2_total", "as_named", constant_series(0.0)),
    carbon_dioxide_release=(
        "co2_total",
        "reversed",
        [(t, -grams) for t, grams in counter("carbon_dioxide", 1.8)],
    ),
)
RATES = _exchange(
    "rates",
    "rate",
    {"divided_by": {"constant": 1.0}},
    oxygen_uptake=("our", "as_named", constant_series(0.0)),
    carbon_dioxide_release=("cer", "as_named", constant_series(0.18)),
)


def closure_spec(element, run, absent=(), gas=None):
    species = []
    for code, inputs in run.items():
        entry = {"inputs": {role: metric_ref(METRICS[code, role]) for role in inputs}}
        species.append(entry if "concentration" in inputs else entry | {"sort": "flow_only"})
    return ScientificSpecV2.model_validate(
        {
            "schema_version": 2,
            "inputs": {},
            "species": species,
            "absent_gases": list(absent),
            "gas": gas,
            "calculation": {
                "method": "closure:v1",
                "parameters": {"element": element, "max_bracket_gap_hours": 5},
            },
        }
    )


def run_inputs(run, gas_series=None):
    return {
        entry_key(index, role): run_input(points)
        for index, inputs in enumerate(run.values())
        for role, points in inputs.items()
    } | {key: run_input(points) for key, points in (gas_series or {}).items()}


def evaluate_fixture(spec, inputs, identities, species, *, volume=LITRE, calibrations=None):
    facts, channels = vessel_facts(RUN, VOLUME, volume, calibrations=calibrations or {})
    return evaluate_balance_spec(spec, inputs, identities, species, facts=facts, channels=channels)


def close(element, run, absent=(), gas=(None, None)):
    form, series = gas
    return evaluate_fixture(
        closure_spec(element, run, absent, form), run_inputs(run, series), IDENTITIES, SPECIES
    )


def anaerobic_scoring_run() -> CorpusRun:
    """The anaerobic hand case of the element closure as an exported run of one litre.

    The run takes in 1 mol of glucose. It ends with 1.8 mol of ethanol and 0.5 C-mol of
    biomass, and releases 1.8 mol of CO2 over ten hours. Another 0.06 mol of carbon goes
    to an exported protein without a catalogue formula and 0.04 mol to a hidden by-product.
    """
    online = tuple(hour / 2 for hour in range(21))
    flat = Readings(online, tuple(1.0 for _ in online))
    channels = {
        columns.VOLUME: flat,
        columns.GLUCOSE: Readings((0.0, 10.0), (0.0, 0.0)),
        columns.GLUCOSE_DELIVERED: Readings(online, tuple(0.180156 * hour / 10 for hour in online)),
        columns.ETHANOL: Readings((0.0, 10.0), (0.0, 1.8 * 46.069)),
        columns.DRY_CELL_WEIGHT: Readings((0.0, 10.0), (0.0, 0.5 * 24.6263)),
        "Product Concentration (g/L)": Readings((0.0, 10.0), (0.0, 0.06 * 22.34)),
        columns.CER: Readings(online, tuple(180.0 for _ in online)),
        columns.OUR: Readings(online, tuple(0.0 for _ in online)),
    }
    biomass = {"formula": "CH1.8O0.5N0.2", "ash_fraction": 0.0}
    truth = {
        "balance": {
            "element_closure": {
                "biomass": biomass,
                "carbon": {
                    "pools": {
                        "glucose": {"delivered_mol": 6.0},
                        "ethanol": {"end_mol": 3.6},
                        "biomass": {"end_mol": 0.5},
                        "carbon_dioxide": {"removed_mol": 1.8},
                        "product": {"end_mol": 0.06},
                        "hidden_byproduct": {"end_mol": 0.04},
                    },
                    "expected": {"closure": 5.96 / 6.0},
                },
                "electrons": {
                    "pools": {
                        "glucose": {"delivered_mol": 24.0},
                        "ethanol": {"end_mol": 21.6},
                        "biomass": {"end_mol": 2.1},
                        "product": {"end_mol": 0.06 * 4.15},
                        "hidden_byproduct": {"end_mol": 0.3 - 0.06 * 4.15},
                    },
                    "expected": {"closure": (23.7 + 0.06 * 4.15) / 24.0},
                },
                "nitrogen": None,
            }
        }
    }
    return CorpusRun("anaerobic", "hand", truth, channels)
