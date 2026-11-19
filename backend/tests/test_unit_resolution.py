from fractions import Fraction
from uuid import uuid4

import pytest

from app.core.record_producers import UNIT_RAW_LIMIT
from app.models.domain import MeasurementType, Unit, UnitResolutionState
from app.services.unit_conversion import conversion_rule_identity, units_share_dimension
from app.services.unit_resolution import (
    AssayUnitIncompatibleError,
    UnitResolver,
    assay_canonical_value,
    symbol_lookup_key,
)

MICRO_SIGN = "µ"
GREEK_MU = "μ"


def _unit(symbol: str, *, base: Unit | None = None, factor: Fraction | None = None) -> Unit:
    unit = Unit(id=uuid4(), symbol=symbol, name=symbol, unit_type="concentration")
    if base is not None:
        unit.base_unit_id = base.id
        unit.base_unit = base
        unit.set_conversion_factor(factor)
    return unit


@pytest.fixture
def catalog() -> dict[str, Unit]:
    grams_per_liter = _unit("g/L")
    milligrams_per_liter = _unit(
        "mg/L", base=grams_per_liter, factor=Fraction(1, 1000)
    )
    micrograms_per_liter = _unit(
        f"{GREEK_MU}g/L", base=grams_per_liter, factor=Fraction(1, 1_000_000)
    )
    rpm = Unit(id=uuid4(), symbol="RPM", name="rpm", unit_type="rotational_speed")
    return {
        "g/L": grams_per_liter,
        "mg/L": milligrams_per_liter,
        "ug/L": micrograms_per_liter,
        "RPM": rpm,
    }


class TestSymbolMatching:
    def test_absent_when_no_symbol_or_only_whitespace(self, catalog):
        resolver = UnitResolver(catalog.values())

        for supplied in (None, "", "   "):
            assert resolver.resolve(supplied).state is UnitResolutionState.ABSENT

    def test_exact_symbol_resolves(self, catalog):
        resolution = UnitResolver(catalog.values()).resolve("g/L")

        assert resolution.state is UnitResolutionState.RESOLVED
        assert resolution.unit is catalog["g/L"]
        assert resolution.supplied_symbol == "g/L"

    def test_unknown_symbol_is_explicit_unresolved_and_keeps_its_text(self, catalog):
        resolution = UnitResolver(catalog.values()).resolve("grams/L")

        assert resolution.state is UnitResolutionState.EXPLICIT_UNRESOLVED
        assert resolution.unit is None
        assert resolution.supplied_symbol == "grams/L"

    def test_case_is_not_folded(self, catalog):
        resolver = UnitResolver(catalog.values())

        assert resolver.resolve("mg/l").state is UnitResolutionState.EXPLICIT_UNRESOLVED
        assert resolver.resolve("MG/L").state is UnitResolutionState.EXPLICIT_UNRESOLVED
        assert resolver.resolve("rpm").state is UnitResolutionState.EXPLICIT_UNRESOLVED
        assert resolver.resolve("RPM").unit is catalog["RPM"]

    def test_micro_sign_and_greek_mu_name_one_unit(self, catalog):
        resolver = UnitResolver(catalog.values())

        assert resolver.resolve(f"{MICRO_SIGN}g/L").unit is catalog["ug/L"]
        assert resolver.resolve(f"{GREEK_MU}g/L").unit is catalog["ug/L"]

    def test_a_stated_unit_that_reaches_the_reader_cut_is_explicit_unresolved(self, catalog):
        resolver = UnitResolver(catalog.values())
        under = "g/L".ljust(UNIT_RAW_LIMIT - 1)

        reached = [
            resolver.resolve_stated(text)
            for text in ("g/L".ljust(UNIT_RAW_LIMIT), " " * UNIT_RAW_LIMIT)
        ]

        assert resolver.resolve_stated(under).unit is catalog["g/L"]
        assert [(item.state, item.unit) for item in reached] == [
            (UnitResolutionState.EXPLICIT_UNRESOLVED, None),
            (UnitResolutionState.EXPLICIT_UNRESOLVED, None),
        ]

    def test_surrounding_whitespace_is_trimmed(self, catalog):
        assert UnitResolver(catalog.values()).resolve(" g/L ").unit is catalog["g/L"]

    def test_lookup_key_folds_only_the_micro_sign(self):
        assert symbol_lookup_key(f"{MICRO_SIGN}m") == f"{GREEK_MU}m"
        assert symbol_lookup_key("mS") == "mS"
        assert symbol_lookup_key("10^6 cells/mL") == "10^6 cells/mL"

    def test_an_alias_resolves_and_never_shadows_a_catalog_symbol(self, catalog):
        resolver = UnitResolver(
            catalog.values(),
            [("grams/L", catalog["g/L"]), ("RPM", catalog["mg/L"])],
        )

        assert resolver.resolve("grams/L").unit is catalog["g/L"]
        assert resolver.resolve("RPM").unit is catalog["RPM"]


class TestDimensionalCompatibility:
    def test_units_of_one_root_are_compatible(self, catalog):
        assert units_share_dimension(catalog["mg/L"], catalog["g/L"])
        assert units_share_dimension(catalog["mg/L"], catalog["ug/L"])

    def test_units_of_different_roots_are_not(self, catalog):
        assert not units_share_dimension(catalog["RPM"], catalog["g/L"])

    def test_conversion_rule_identity_names_the_ratios_on_both_chains(self, catalog):
        identity = conversion_rule_identity(catalog["mg/L"], catalog["g/L"])

        assert identity == "mg/L[1/1000,0]>g/L|g/L"


class TestAcceptedSymbols:
    def test_a_canonical_unit_accepts_only_its_dimension(self, catalog):
        resolver = UnitResolver(catalog.values())
        metric = MeasurementType(
            id=uuid4(), code="glucose", name="Glucose", default_unit_id=catalog["mg/L"].id
        )

        assert resolver.accepted_symbols(metric) == ["g/L", "mg/L", f"{GREEK_MU}g/L"]

    def test_without_a_canonical_unit_every_catalog_symbol_is_accepted(self, catalog):
        resolver = UnitResolver(catalog.values(), aliases=[("grams/L", catalog["g/L"])])
        metric = MeasurementType(id=uuid4(), code="od_600", name="OD")

        assert resolver.accepted_symbols(metric) == ["RPM", "g/L", "mg/L", f"{GREEK_MU}g/L"]


class TestAssayCanonicalValue:
    def test_converts_exactly_to_the_analytes_canonical_unit(self, catalog):
        metric = MeasurementType(id=uuid4(), code="glucose", name="Glucose")

        assert assay_canonical_value(metric, catalog["g/L"], catalog["mg/L"], 1000.0) == 1.0

    def test_refuses_a_unit_of_another_dimension(self, catalog):
        metric = MeasurementType(id=uuid4(), code="glucose", name="Glucose")

        with pytest.raises(AssayUnitIncompatibleError) as excinfo:
            assay_canonical_value(metric, catalog["g/L"], catalog["RPM"], 1000.0)

        assert excinfo.value.code == "assay_unit_incompatible"
        assert excinfo.value.context == {
            "analyte": "glucose",
            "unit": "RPM",
            "canonical_unit": "g/L",
        }

    def test_a_metric_without_a_canonical_unit_normalizes_nothing(self, catalog):
        metric = MeasurementType(id=uuid4(), code="od_600", name="OD")

        assert assay_canonical_value(metric, None, catalog["RPM"], 1.0) is None
