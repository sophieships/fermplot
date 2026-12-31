"""Tests for MetricResolver service."""

import pytest
from sqlalchemy import delete

from app.db.database import SessionLocal
from app.db.seeds.runner import seed_metrics
from app.models.domain import MeasurementType
from app.services.metric_resolver import MetricResolver

pytestmark = pytest.mark.integration


@pytest.fixture
def catalog(requires_postgres):
    """Return a function that replaces the metric catalog and opens a resolver on it."""
    with SessionLocal() as db:

        def replace(*metrics: MeasurementType) -> MetricResolver:
            db.execute(delete(MeasurementType))
            db.add_all(metrics)
            db.flush()
            return MetricResolver(db)

        yield replace


def _metric(code: str, name: str, **fields) -> MeasurementType:
    return MeasurementType(code=code, name=name, **fields)


def test_headers_match_once_their_unit_suffix_and_spacing_are_dropped(catalog):
    resolver = catalog(
        _metric("temperature", "Temperature"),
        _metric("dissolved_oxygen", "DO"),
        _metric("glucose", "Glucose"),
        _metric("ph_online", "pH", alternative_names=["Acidity"]),
        _metric("od_600", "OD 600"),
        _metric("optical_density", "OD"),
    )

    for header, code in {
        "Temperature (°C)": "temperature",
        "DO (%)": "dissolved_oxygen",
        "Glucose (g/L)": "glucose",
        "Temperature": "temperature",
        "pH": "ph_online",
        "ph_online": "ph_online",
        "Acidity": "ph_online",
        "  Temperature  ": "temperature",
        "OD 600": "od_600",
        "OD (600nm)": "optical_density",
        "pH [pH]": "ph_online",
        "OD 600 [AU]": "od_600",
    }.items():
        result = resolver.resolve(header)
        assert (result.metric and result.metric.code, result.confidence) == (code, 100.0), header


def test_no_match_returns_empty_candidates(catalog):
    result = catalog(_metric("ph_online", "Online pH")).resolve("completely_unknown_metric")

    assert (result.metric, result.confidence, result.candidates) == (None, 0.0, [])


def test_an_inactive_metric_is_not_matched(catalog):
    result = catalog(_metric("ph_online", "Online pH", is_active=False)).resolve("ph_online")

    assert result.metric is None


def test_a_header_close_to_several_metrics_offers_them_as_candidates(catalog):
    resolver = catalog(
        _metric("temperature_c", "Temperature Celsius"),
        _metric("temperature_f", "Temperature Fahrenheit"),
    )

    assert {metric.code for metric, _ in resolver.resolve("temperature").candidates} == {
        "temperature_c",
        "temperature_f",
    }


def test_exact_name_collision_returns_ambiguous_candidates(catalog):
    result = catalog(
        _metric("glucose_method_hplc", "Glucose", method="HPLC"),
        _metric("glucose_method_enzymatic", "Glucose", method="enzymatic"),
    ).resolve("Glucose")

    assert (result.metric, result.confidence) == (None, 100.0)
    assert [candidate.code for candidate, _ in result.candidates] == [
        "glucose_method_enzymatic",
        "glucose_method_hplc",
    ]


def test_seeded_metrics_resolve_title_case_headers_but_not_cumulative_product(requires_postgres):
    with SessionLocal() as db:
        seed_metrics(db)
        resolver = MetricResolver(db)

        for header, code in {
            "Dissolved Oxygen (%)": "do",
            "Glucose Concentration (g/L)": "glucose",
            "Viable Cell Density": "viable_cell_density",
            "Product Mass in Vessel (kg)": "product",
            "Product (kg)": "product",
        }.items():
            result = resolver.resolve(header)
            assert (result.metric and result.metric.code, result.confidence) == (code, 100.0)
            assert len(result.candidates) == 1, header
        for header in ("Cumulative Product Mass (kg)", "Cumulative Product [kg]"):
            assert resolver.resolve(header).metric is None, header


def test_catalogue_aliases_cannot_change_the_quantity_or_control_role(catalog):
    resolver = catalog(
        _metric(
            "oxygen",
            "Dissolved oxygen",
            alternative_names=[
                "Dissolved CO2",
                "Off-gas O2",
                "DO SP",
                "Probe output",
                "DO Sensor",
                "Probe state",
            ],
        ),
        _metric("density", "Live cell density", alternative_names=["Live Cell Count"]),
        _metric("spread", "Height SD", alternative_names=["Height Mean"]),
        _metric("cell_count", "Cell count", alternative_names=["Cell density"]),
        _metric("average", "Diameter mean", alternative_names=["Diameter SD"]),
        _metric(
            "lactose",
            "Lactose",
            species="lactose",
            quantity_kind="concentration",
            alternative_names=["Maltose concentration"],
        ),
        _metric(
            "volume", "Liquid volume", quantity_kind="volume", alternative_names=["Liquid flow"]
        ),
    )
    assert resolver.resolve("DO Sensor (%)").metric.code == "oxygen"
    for column in [
        "Dissolved CO2",
        "Off-gas O2",
        "DO SP",
        "Probe output",
        "Probe state",
        "Live Cell Count",
        "Diameter SD",
        "Height Mean",
        "Cell density",
        "Maltose concentration",
        "Liquid flow",
    ]:
        result = resolver.resolve(column)
        assert result.metric is None and result.candidates, column
    assert resolver.resolve("DO Sensor", "mV").metric is None
    assert resolver.resolve("DO Sensor", "%", source_header="Controller output").metric is None


def test_partial_pressure_and_saturation_share_a_tag_but_not_a_unit(requires_postgres):
    with SessionLocal() as db:
        resolver = MetricResolver(db)
        bare = resolver.resolve("pO₂")
        assert bare.metric is None
        assert {metric.code for metric, _ in bare.candidates} == {"do", "po2"}
        for header, code in {
            "pO₂ (mmHg)": "po2",
            "pO₂ (% a.s.)": "do",
            "Acetat [g/L]": "acetate_conc",
            "Glutamin [mM]": "glutamine_conc",
            "Etanol (g/L)": "ethanol_conc",
            "Biomasse [g/L]": "dry_cell_weight",
            "Off gas O2 (%)": "o2_percent",
            "Feed rate [g/h]": "feed_mass_rate",
            "Feed pump [mL/h]": "feed_volume_rate",
        }.items():
            result = resolver.resolve(header)
            assert result.metric is not None and result.metric.code == code, header
