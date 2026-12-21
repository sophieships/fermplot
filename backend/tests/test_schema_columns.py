import pytest

from app.db.database import SessionLocal
from app.models.domain import MeasurementType, Unit
from app.services.schema_columns import match_columns
from tests.factories.catalogue_metrics import create_metric
from tests.unit_resolution_support import adopt_default_units

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("requires_postgres")]


def _bindings(*headers: str):
    with SessionLocal() as db:
        bindings = []
        for match in match_columns(db, list(headers)):
            rule = match.rule
            if rule is None:
                assert match.suggestion is None
                bindings.append(None)
                continue
            metric = db.get_one(MeasurementType, rule.metric_id)
            unit = db.get_one(Unit, rule.unit_id)
            bindings.append((metric.code, unit.symbol, match.suggestion))
        return bindings


def test_exact_display_names_and_codes_bind_the_stated_unit_in_header_order():
    adopt_default_units({"temperature": "C", "glucose": "g/L", "ph": "pH"})
    assert _bindings(" \ufeff glucose ( mg/L ) ", "Temperature [°C]", "Acidity (pH) [pH]") == [
        ("glucose", "mg/L", None),
        ("temperature", "C", None),
        ("ph", "pH", None),
    ]


def test_only_bounded_name_and_unit_corrections_get_suggestions():
    adopt_default_units({"temperature": "C", "glucose": "g/L"})
    assert _bindings(
        "Temprature [°C]",
        "Temperature [°c]",
        "Tempratuer [°c]",
        "Glucose concentration [g/l]",
        "glucsoe [mg/L]",
        "glcsoe [g/L]",
        "glucose [Mg/L]",
    ) == [
        ("temperature", "C", "Temperature [°C]"),
        ("temperature", "C", "Temperature [°C]"),
        ("temperature", "C", "Temperature [°C]"),
        ("glucose", "g/L", "Glucose concentration [g/L]"),
        ("glucose", "mg/L", "Glucose concentration [mg/L]"),
        None,
        None,
    ]


def test_suggestions_keep_catalog_species_even_when_the_metric_is_missing():
    adopt_default_units(
        {
            "methanol_delivered": "kg",
            "methanol_conc": "g/L",
            "lactose_conc": "g/L",
            "acetate_conc": "g/L",
        }
    )
    assert _bindings(
        "Ethanol delivered [kg]",
        "ethanol_delivered [kg]",
        "Maltose concentration [g/L]",
        "Acetone concentration [g/L]",
        "Methane concentration [g/L]",
        "Lactulose concentration [g/L]",
    ) == [None, None, None, None, None, None]
    assert _bindings("Lactose concentrtion [g/L]") == [
        ("lactose_conc", "g/L", "Lactose concentration [g/L]")
    ]


def test_unchanged_words_do_not_raise_the_edit_limit_for_a_typo():
    adopt_default_units({"glucose": "g/L"})
    assert _bindings("Glcsoe concentration [g/L]", "Glucsoe concentration [g/L]") == [
        None,
        ("glucose", "g/L", "Glucose concentration [g/L]"),
    ]


def test_similar_names_cannot_suggest_a_different_compound():
    adopt_default_units({"ethanol_conc": "g/L", "methanol_conc": "g/L", "lactose_conc": "g/L"})
    assert _bindings(
        "Ethanal concentration [g/L]",
        "Methanal concentration [g/L]",
        "Lactone concentration [g/L]",
        "Ethaonl concentration [g/L]",
        "Ethanol concentration [g/L]",
    ) == [
        None,
        None,
        None,
        ("ethanol_conc", "g/L", "Ethanol concentration [g/L]"),
        ("ethanol_conc", "g/L", None),
    ]


def test_a_missing_or_incompatible_unit_never_uses_the_default_or_changes_metric():
    adopt_default_units({"temperature": "C", "glucose": "g/L"})
    assert _bindings(
        "Temperature", "Temperature []", "Temperature [g/L]", "Temprature [g/l]", "glucose [mM]"
    ) == [None, None, None, None, None]


def test_short_codes_offer_case_corrections_only_for_a_single_catalog_match():
    adopt_default_units({"ph": "pH", "do": "%", "od_600": "AU", "temperature": "C"})
    assert _bindings("pH [pH]", "DO [%]", "OD [%]", "od_650 [AU]", "Temp [C]") == [
        ("ph", "pH", "Acidity (pH) [pH]"),
        ("do", "%", "Dissolved oxygen [%]"),
        None,
        None,
        None,
    ]
    create_metric("second_probe", name="PH")
    adopt_default_units({"second_probe": "pH"})
    assert _bindings("pH [pH]", "ph [pH]") == [None, ("ph", "pH", None)]


def test_duplicate_display_names_and_equidistant_typos_have_no_winner():
    create_metric("temperature_probe", name="Temperature")
    adopt_default_units(
        {
            "temperature": "C",
            "temperature_probe": "C",
            "glutamine_conc": "mM",
            "glutamate_conc": "mM",
        }
    )
    assert _bindings("Temperature [C]", "Glutamite concentration [mM]", "temperature [C]") == [
        None,
        None,
        ("temperature", "C", None),
    ]


def test_inactive_metrics_and_metrics_without_a_known_dimension_do_not_bind():
    create_metric("retired_probe", is_active=False)
    create_metric("new_probe")
    adopt_default_units({"retired_probe": "C"})
    assert _bindings("retired_probe [C]", "new_probe [C]") == [None, None]


def test_gas_matches_require_a_registered_reference_and_a_compatible_role():
    create_metric("measured_flow_sp", quantity_kind="inlet_gas_flow")
    adopt_default_units(
        {"airflow_lpm": "mol/h", "airflow_setpoint": "mol/h", "measured_flow_sp": "mol/h"}
    )
    assert _bindings(
        "Air flow rate [NL/min 0°C 1 atm]",
        "Air flow setpoint [mol/h]",
        "Air flow rate [L/min]",
        "measured_flow_sp [mol/h]",
    ) == [
        ("airflow_lpm", "NL/min 0°C 1 atm", None),
        ("airflow_setpoint", "mol/h", None),
        None,
        None,
    ]
