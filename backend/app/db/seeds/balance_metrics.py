"""Seeded metrics for the gas, bottle and density channels a reactor balance reads."""

from typing import NotRequired, TypedDict


class SeedMetric(TypedDict):
    """Keyword arguments for a seeded measurement type."""

    code: str
    name: str
    description: str
    measurement_category: str
    is_timeseries: bool
    alternative_names: list[str]
    analysis_role: NotRequired[str]
    quantity_kind: NotRequired[str]
    species: NotRequired[str | None]
    valid_range_min: NotRequired[float | None]
    valid_range_max: NotRequired[float]
    quality_rules: NotRequired[list[dict[str, object]]]


def _metric(
    code: str,
    name: str,
    description: str,
    names: list[str],
    kind: str,
    species: str | None = None,
    **fields: str | float | None,
) -> SeedMetric:
    return {
        "code": code,
        "name": name,
        "description": description,
        "measurement_category": "process_variable",
        "is_timeseries": True,
        "alternative_names": names,
        "valid_range_min": 0,
        "quantity_kind": kind,
        "species": species,
        **fields,
    }


def _fraction(
    code: str,
    name: str,
    description: str,
    names: list[str],
    kind: str,
    species: str,
    **fields: str | float | None,
) -> SeedMetric:
    return _metric(code, name, description, names, kind, species, valid_range_max=100, **fields)


BALANCE_METRICS: list[SeedMetric] = [
    _metric(
        "airflow_lpm",
        "Air flow rate",
        "Air flow into the vessel",
        ["Air Flow", "Airflow", "Air (L/min)", "Air Flow (LPM)"],
        "inlet_gas_flow",
    ),
    _metric(
        "airflow_setpoint",
        "Air flow setpoint",
        "Air flow setpoint into the vessel",
        ["Air Flow SP", "Airflow Setpoint"],
        "inlet_gas_flow_setpoint",
    ),
    _metric(
        "o2_flow",
        "O2 flow in",
        "Oxygen flow into the vessel",
        ["O2 Flow", "Oxygen Flow", "O2 In"],
        "inlet_gas_flow",
    ),
    _metric(
        "o2_flow_setpoint",
        "O2 flow setpoint",
        "Oxygen flow setpoint into the vessel",
        ["O2 Flow SP"],
        "inlet_gas_flow_setpoint",
    ),
    _metric(
        "co2_flow",
        "CO2 flow in",
        "Carbon dioxide flow into the vessel",
        ["CO2 Flow", "CO2 In"],
        "inlet_gas_flow",
    ),
    _metric(
        "co2_flow_setpoint",
        "CO2 flow setpoint",
        "Carbon dioxide flow setpoint into the vessel",
        ["CO2 Flow SP"],
        "inlet_gas_flow_setpoint",
    ),
    _metric(
        "off_gas_flow",
        "Off-gas flow",
        "Gas flow out of the vessel",
        ["Offgas Flow", "Exhaust Flow", "Outlet Gas Flow"],
        "outlet_gas_flow",
    ),
    _metric(
        "analyser_sample_flow",
        "Analyzer sample flow",
        "Gas drawn through the off-gas analyzer for sampling",
        ["Analyser Sample Flow", "Sample Gas Flow"],
        "analyser_sample_flow",
    ),
    _fraction(
        "inlet_o2_percent",
        "Inlet O2",
        "Oxygen percentage in the inlet gas",
        ["Inlet O2 (%)", "O2 Inlet"],
        "inlet_gas_fraction",
        "oxygen",
    ),
    _fraction(
        "inlet_co2_percent",
        "Inlet CO2",
        "Carbon dioxide percentage in the inlet gas",
        ["Inlet CO2 (%)", "CO2 Inlet"],
        "inlet_gas_fraction",
        "carbon_dioxide",
    ),
    _fraction(
        "inlet_n2_percent",
        "Inlet N2",
        "Nitrogen gas percentage in the inlet gas",
        ["Inlet N2 (%)", "N2 Inlet"],
        "inlet_gas_fraction",
        "dinitrogen",
    ),
    _fraction(
        "inlet_ar_percent",
        "Inlet Ar",
        "Argon percentage in the inlet gas",
        ["Inlet Ar (%)", "Ar Inlet"],
        "inlet_gas_fraction",
        "argon",
    ),
    _fraction(
        "inlet_h2o_percent",
        "Inlet H2O",
        "Water vapor percentage in the inlet gas",
        ["Inlet H2O (%)", "H2O Inlet"],
        "inlet_gas_fraction",
        "water",
    ),
    _fraction(
        "o2_percent",
        "O2 off-gas",
        "Oxygen percentage in off-gas",
        ["O2", "O2 (%)", "Oxygen", "Off-gas O2"],
        "outlet_gas_fraction",
        "oxygen",
    ),
    _fraction(
        "co2_percent",
        "CO2 off-gas",
        "Carbon dioxide percentage in off-gas",
        ["CO2", "CO2 (%)", "Carbon Dioxide", "Off-gas CO2"],
        "outlet_gas_fraction",
        "carbon_dioxide",
        analysis_role="peak",
    ),
    _fraction(
        "n2_percent",
        "N2 off-gas",
        "Nitrogen gas percentage in off-gas",
        ["N2", "N2 (%)", "Off-gas N2"],
        "outlet_gas_fraction",
        "dinitrogen",
    ),
    _fraction(
        "ar_percent",
        "Ar off-gas",
        "Argon percentage in off-gas",
        ["Ar (%)", "Off-gas Ar"],
        "outlet_gas_fraction",
        "argon",
    ),
    _fraction(
        "h2o_percent",
        "H2O off-gas",
        "Water vapor percentage in off-gas",
        ["H2O (%)", "Off-gas H2O"],
        "outlet_gas_fraction",
        "water",
    ),
    _metric(
        "our",
        "Oxygen uptake rate",
        "Oxygen uptake rate in mmol/L/hr",
        ["OUR", "OUR (mmol/L*hr)", "Oxygen Uptake Rate"],
        "volumetric_consumption_rate",
        "oxygen",
        analysis_role="peak",
        valid_range_min=None,
    ),
    _metric(
        "cer",
        "Carbon evolution rate",
        "Carbon evolution rate in mmol/L/hr",
        ["CER", "CER (mmol/L*hr)", "Carbon Evolution Rate"],
        "volumetric_evolution_rate",
        "carbon_dioxide",
        analysis_role="peak",
        valid_range_min=None,
    ),
    _metric(
        "vessel_our",
        "Vessel OUR",
        "Oxygen uptake rate of the whole vessel",
        ["Total OUR"],
        "vessel_consumption_rate",
        "oxygen",
        valid_range_min=None,
    ),
    _metric(
        "vessel_cer",
        "Vessel CER",
        "Carbon dioxide evolution rate of the whole vessel",
        ["Total CER"],
        "vessel_evolution_rate",
        "carbon_dioxide",
        valid_range_min=None,
    ),
    _metric(
        "o2_uptake_total",
        "Cumulative O2 uptake",
        "Net oxygen taken up from the gas so far",
        ["Total O2 Uptake"],
        "cumulative_net_gas_exchange",
        "oxygen",
        valid_range_min=None,
    ),
    _metric(
        "co2_release_total",
        "Cumulative CO2 release",
        "Net carbon dioxide released to the gas so far",
        ["Total CO2 Release"],
        "cumulative_net_gas_exchange",
        "carbon_dioxide",
        valid_range_min=None,
    ),
    _metric(
        "broth_density",
        "Broth density",
        "Density of the broth",
        ["Density"],
        "density",
    ),
    _metric(
        "feed_bottle_mass",
        "Feed bottle mass",
        "Measured mass of the feed bottle",
        ["Feed Bottle", "Feed Balance"],
        "bottle_mass",
    ),
    _metric(
        "base_bottle_mass",
        "Base bottle mass",
        "Measured mass of the base bottle",
        ["Base Bottle", "Base Balance"],
        "bottle_mass",
    ),
    _metric(
        "acid_bottle_mass",
        "Acid bottle mass",
        "Measured mass of the acid bottle",
        ["Acid Bottle", "Acid Balance"],
        "bottle_mass",
    ),
]
