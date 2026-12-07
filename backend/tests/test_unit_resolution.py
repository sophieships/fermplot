from fractions import Fraction
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest

from app.core.composition import FormulaKind, read_formula
from app.core.csv_processor import CSVProcessor
from app.core.gas_references import excluded_quantity_kinds
from app.core.record_producers import UNIT_RAW_LIMIT
from app.kernel.refusals import Refusal
from app.models.domain import MeasurementType, Run, Sample, Unit, UnitResolutionState
from app.schemas.samples import AssayResultCreateRequest
from app.services import sample_commands
from app.services.audit_context import AuditContext
from app.services.command_receipts import CommandContext
from app.services.gas_flow_check import ProposedBinding, check_channel_binding
from app.services.scientific_eligibility import UnitFingerprints
from app.services.unit_conversion import normalize_value
from app.services.unit_resolution import (
    AssayUnitIncompatibleError,
    UnitResolver,
    assay_canonical_value,
    assay_species_basis,
    symbol_lookup_key,
)

MICRO_SIGN = "µ"
GREEK_MU = "μ"


def _unit(
    symbol: str,
    *,
    base: Unit | None = None,
    factor: Fraction | None = None,
    unit_id: UUID | None = None,
) -> Unit:
    unit = Unit(id=unit_id or uuid4(), symbol=symbol, name=symbol, unit_type="concentration")
    if base is not None:
        unit.base_unit_id = base.id
        unit.base_unit = base
        unit.set_conversion_factor(factor)
    return unit


@pytest.fixture
def catalog() -> dict[str, Unit]:
    grams_per_liter = _unit("g/L")
    milligrams_per_liter = _unit("mg/L", base=grams_per_liter, factor=Fraction(1, 1000))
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

    def test_molar_flow_units_resolve_by_catalog_symbol_only(self, caplog):
        root = _unit("mol/h")
        reference = _unit(
            "SL/h 20°C 1 atm", base=root, factor=Fraction(144_750_000_000, 3_481_978_166_381)
        )
        resolver = UnitResolver(
            [root, reference],
            [("moles/hour", root), ("sL/hr", reference), ("sL/hr@20°C", reference)],
        )

        for symbol in ("moles/hour", "sL/hr", "sL/hr@20°C"):
            result = resolver.resolve(symbol)
            assert (result.state.value, result.unit) == ("explicit_unresolved", None)
            assert repr(symbol) in caplog.text
        assert resolver.resolve("mol/h").unit is root
        result = resolver.resolve("SL/h 20°C 1 atm")
        assert (result.state.value, result.unit) == ("resolved", reference)
        assert resolver.binding_by_id(reference.id) is reference

    def test_unregistered_or_incorrect_molar_flow_units_cannot_be_bound(self, catalog):
        root = _unit("mol/h")
        bare = _unit("Nl/min", base=root, factor=Fraction(1))
        wrong_factor = _unit("SL/min 20°C 1 atm", base=root, factor=Fraction(5, 2))
        wrong_offset = _unit(
            "SL/h 20°C 1 atm", base=root, factor=Fraction(144_750_000_000, 3_481_978_166_381)
        )
        wrong_offset.set_conversion_offset(Fraction(1))
        indirect = _unit(
            "NL/min 0°C 1 atm", base=bare, factor=Fraction(965_000_000_000, 360_491_343_509)
        )
        unregistered_descendant = _unit("legacy-flow", base=bare, factor=Fraction(1))
        wrong_root = _unit("SL/h 20°C 100 kPa")
        invalid = (bare, wrong_factor, wrong_offset, indirect, unregistered_descendant, wrong_root)
        resolver = UnitResolver([root, *invalid, *catalog.values()], [("Nl/min", catalog["g/L"])])
        metric = MeasurementType(code="airflow", name="Air flow", default_unit_id=root.id)

        for unit in invalid:
            result = resolver.resolve(unit.symbol)
            assert (result.state.value, result.unit) == ("explicit_unresolved", None)
            assert resolver.binding_by_id(unit.id) is None
            assert resolver.by_id(unit.id) is unit
        assert resolver.accepted_symbols(metric, {}) == ["mol/h"]

    def test_a_volumetric_flow_root_can_still_resolve(self):
        volume = _unit("Nl/min")
        resolver = UnitResolver([_unit("mol/h"), volume])

        assert resolver.resolve("Nl/min").unit is volume

    def test_a_cyclic_unit_chain_does_not_block_other_symbol_lookups(self):
        ph = _unit("pH")
        first = _unit("legacy-a")
        second = _unit("legacy-b", base=first, factor=Fraction(1))
        first.base_unit = second
        first.base_unit_id = second.id
        resolver = UnitResolver([_unit("mol/h"), ph, first, second], [("legacy", first)])

        assert resolver.resolve("pH").state.value == "resolved"
        with pytest.raises(ValueError, match="Unit conversion cycle detected"):
            normalize_value(1.0, resolver.resolve("legacy").unit, ph)

    def test_a_rejected_row_does_not_hide_the_exact_catalog_symbol(self, catalog):
        root = _unit("mol/h")
        factor = Fraction(144_750_000_000, 3_481_978_166_381)
        reference = _unit("SL/h 20°C 1 atm", base=root, factor=factor)
        padded = _unit(" SL/h 20°C 1 atm", base=root, factor=factor)
        resolver = UnitResolver(
            [root, padded, reference, *catalog.values()], [("SL/h 20°C 1 atm", catalog["g/L"])]
        )

        result = resolver.resolve("SL/h 20°C 1 atm")
        assert (result.state.value, result.unit) == ("resolved", reference)


@pytest.mark.parametrize(
    ("stated", "chosen", "chosen_by", "expected"),
    [
        (
            "sccm",
            "SL/min 20°C 1 atm",
            "mapping",
            ("explicit_unresolved", "gas_unit_contradicts_header", None, None),
        ),
        (
            "sL/h",
            "SL/min 20°C 1 atm",
            "profile",
            ("explicit_unresolved", "gas_unit_contradicts_header", None, None),
        ),
        (
            "Nl/min",
            "NL/min 0°C 1 atm",
            "mapping",
            ("resolved", None, "mapping", UUID("00000000-0000-0000-0000-000000000002")),
        ),
        (
            "Nl/min",
            "NL/min 0°C 1 atm",
            "profile",
            ("resolved", None, "profile", UUID("00000000-0000-0000-0000-000000000002")),
        ),
        (
            "unreadable",
            "SL/min 20°C 1 atm",
            "mapping",
            ("explicit_unresolved", "gas_unit_contradicts_header", None, None),
        ),
        (
            "sL/h",
            "sL/h",
            "mapping",
            ("explicit_unresolved", "gas_unit_not_molar_flow", None, None),
        ),
    ],
)
def test_chosen_gas_unit_must_agree_with_stated_volume_rate(stated, chosen, chosen_by, expected):
    root = _unit("mol/h", unit_id=UUID("00000000-0000-0000-0000-000000000001"))
    normal = _unit(
        "NL/min 0°C 1 atm",
        base=root,
        factor=Fraction(965_000_000_000, 360_491_343_509),
        unit_id=UUID("00000000-0000-0000-0000-000000000002"),
    )
    standard = _unit(
        "SL/min 20°C 1 atm",
        base=root,
        factor=Fraction(8_685_000_000_000, 3_481_978_166_381),
        unit_id=UUID("00000000-0000-0000-0000-000000000003"),
    )
    volume = _unit("sL/h", unit_id=UUID("00000000-0000-0000-0000-000000000004"))
    units = {unit.symbol: unit for unit in (root, normal, standard, volume)}
    metric = MeasurementType(code="airflow_lpm", name="Airflow", quantity_kind="inlet_gas_flow")
    resolver = UnitResolver(units.values())

    binding = check_channel_binding(
        ProposedBinding(metric, "Air Flow", stated, units[chosen], chosen_by), resolver
    )

    assert (binding.unit_state.value, binding.problem, binding.unit_origin, binding.unit_id) == (
        expected
    )


@pytest.mark.parametrize(
    ("header", "metric_bound", "problem"),
    [
        ("OPC_AIR_in [Nl/min]", True, None),
        ("FAir2.PV [sL/h]", True, None),
        ("FAir2.SP [sL/h]", False, "setpoint_needs_setpoint_metric"),
    ],
)
def test_fresh_binding_and_mapping_edits_read_infors_and_dasgip_labels_the_same_way(
    header, metric_bound, problem
):
    producer = CSVProcessor(require_db=False)
    metric = MeasurementType(code="airflow_lpm", name="Airflow", quantity_kind="inlet_gas_flow")

    binding = check_channel_binding(
        ProposedBinding(
            metric, producer.column_label(header), producer.extract_unit(header), None, None
        ),
        UnitResolver([]),
    )

    assert (binding.metric_bound, binding.problem) == (metric_bound, problem)
    assert (metric.quantity_kind not in excluded_quantity_kinds(header)) is metric_bound


class TestAcceptedSymbols:
    def test_a_canonical_unit_accepts_only_its_dimension(self, catalog):
        resolver = UnitResolver(catalog.values())
        metric = MeasurementType(
            id=uuid4(), code="glucose", name="Glucose", default_unit_id=catalog["mg/L"].id
        )

        assert resolver.accepted_symbols(metric, {}) == ["g/L", "mg/L", f"{GREEK_MU}g/L"]

    def test_without_a_canonical_unit_every_catalog_symbol_is_accepted(self, catalog):
        resolver = UnitResolver(catalog.values(), aliases=[("grams/L", catalog["g/L"])])
        metric = MeasurementType(id=uuid4(), code="od_600", name="OD")

        assert resolver.accepted_symbols(metric, {}) == ["RPM", "g/L", "mg/L", f"{GREEK_MU}g/L"]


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


class TestAssayGasUnits:
    @pytest.fixture
    def gas_units(self):
        root = _unit("mol/h")
        return root, _unit("SL/min 20°C 1 atm", base=root, factor=Fraction(5, 2))

    @pytest.mark.parametrize("selector", ["unit_id", "unit_symbol"])
    def test_manual_assay_refuses_an_invalid_gas_unit(self, gas_units, monkeypatch, selector):
        root, invalid = gas_units
        metric = MeasurementType(
            id=uuid4(), code="airflow", name="Air flow", default_unit_id=root.id
        )
        run = Run(id=uuid4(), workspace_id=uuid4())
        sample = Sample(id=uuid4(), run_id=run.id)
        db = MagicMock()
        db.scalar.return_value = None
        db.query.return_value.filter.return_value.first.return_value = metric
        monkeypatch.setattr(sample_commands, "visible_sample", lambda *_: sample)
        monkeypatch.setattr(sample_commands, "locked_run", lambda *_: run)
        monkeypatch.setattr(
            sample_commands, "load_unit_resolver", lambda _: UnitResolver(gas_units)
        )
        monkeypatch.setattr(
            sample_commands,
            "unit_evidence_fingerprints",
            lambda _: UnitFingerprints({str(metric.id): "0" * 64}),
        )
        monkeypatch.setattr(
            sample_commands,
            "bump_run_data_revisions",
            lambda *_, **__: [SimpleNamespace(data_revision=2)],
        )
        context = cast(
            CommandContext,
            SimpleNamespace(workspace_id=run.workspace_id, audit=AuditContext.test()),
        )
        payload = (
            AssayResultCreateRequest(
                measurement_type_code="airflow", value_numeric=1.0, unit_id=invalid.id
            )
            if selector == "unit_id"
            else AssayResultCreateRequest(
                measurement_type_code="airflow", value_numeric=1.0, unit_symbol="SL/min 20°C 1 atm"
            )
        )

        with pytest.raises(Refusal) as excinfo:
            sample_commands.create_assay_result(db, context, sample.id, payload)

        assert excinfo.value.status == 422
        detail = excinfo.value.detail
        assert isinstance(detail, dict)
        assert detail["code"] == "unknown_unit"
        assert detail["accepted_units"] == ["mol/h"]
        db.add.assert_not_called()


FORMULAS = {
    "acetate": read_formula("C2H3O2", FormulaKind.MOLECULAR, charge=-1),
    "ammonia": read_formula("H3N", FormulaKind.MOLECULAR),
    "glutamine": read_formula("C5H10N2O3", FormulaKind.MOLECULAR),
    "nitrogen": read_formula("N", FormulaKind.MOLECULAR),
    "product": None,
}


@pytest.fixture
def molar(catalog) -> dict[str, Unit]:
    millimolar = _unit("mM")
    micromolar = _unit("uM", base=millimolar, factor=Fraction(1, 1000))
    return {**catalog, "mM": millimolar, "uM": micromolar}


def _metric(species: str | None, reported_as: str | None = None) -> MeasurementType:
    return MeasurementType(
        id=uuid4(), code="analyte", name="Analyte", species=species, reported_as=reported_as
    )


def _convert(metric, canonical, unit, value):
    basis = assay_species_basis(metric, canonical, unit, FORMULAS)
    return assay_canonical_value(metric, canonical, unit, value, basis), basis


class TestSpeciesConversion:
    def test_a_molar_value_becomes_grams_through_the_species_molar_mass(self, molar):
        value, basis = _convert(_metric("acetate"), molar["g/L"], molar["mM"], 10.0)

        assert value == pytest.approx(10 * 59.044 / 1000, rel=1e-12)
        assert (basis.species, basis.molar_mass) == ("acetate", pytest.approx(59.044))

    def test_a_mass_value_becomes_moles_and_each_unit_tree_still_applies(self, molar):
        value, _ = _convert(_metric("acetate"), molar["uM"], molar["mg/L"], 59.044)

        assert value == pytest.approx(1000.0, rel=1e-12)

    def test_a_metric_reported_as_another_species_converts_through_that_one(self, molar):
        value, basis = _convert(_metric("ammonia", "nitrogen"), molar["g/L"], molar["mM"], 100.0)

        assert (value, basis.species) == (pytest.approx(1.4007, rel=1e-12), "nitrogen")

    @pytest.mark.parametrize(
        ("species", "target", "source", "value", "expected"),
        [
            ("ammonia", "mM", "mg/L", 1e-321, 6e-323),
            ("acetate", "g/L", "mM", 6e-323, 5e-324),
            ("acetate", "g/L", "mM", 5e-324, 0.0),
            ("acetate", "g/L", "M", 1e306, 5.9044e307),
        ],
    )
    def test_species_conversion_rounds_only_the_final_value(
        self,
        molar,
        species,
        target,
        source,
        value,
        expected,
    ):
        molar["M"] = _unit("M", base=molar["mM"], factor=Fraction(1000))
        converted, _ = _convert(_metric(species), molar[target], molar[source], value)

        assert converted == expected

    def test_units_of_one_root_take_no_species(self, molar):
        value, basis = _convert(_metric(None), molar["g/L"], molar["mg/L"], 1000.0)

        assert (value, basis) == (1.0, None)

    @pytest.mark.parametrize(
        ("metric", "reason", "species"),
        [
            (_metric(None), "metric_species_missing", None),
            (_metric("product"), "species_formula_missing", "product"),
            (_metric("glutamine", "nitrogen"), "reported_as_not_convertible", "nitrogen"),
        ],
    )
    def test_a_metric_with_no_species_to_convert_through_is_refused_naming_why(
        self, molar, metric, reason, species
    ):
        with pytest.raises(AssayUnitIncompatibleError) as excinfo:
            assay_species_basis(metric, molar["g/L"], molar["mM"], FORMULAS, row=3)

        assert excinfo.value.context == {
            "analyte": "analyte",
            "unit": "mM",
            "canonical_unit": "g/L",
            "row": 3,
            "reason": reason,
            "species": species,
        }

    def test_roots_that_do_not_pair_refuse_whatever_the_species(self, molar):
        with pytest.raises(AssayUnitIncompatibleError) as excinfo:
            assay_species_basis(_metric("acetate"), molar["mM"], molar["RPM"], FORMULAS)

        assert "reason" not in excinfo.value.context

    def test_a_paired_unit_without_a_basis_is_refused(self, molar):
        with pytest.raises(AssayUnitIncompatibleError):
            assay_canonical_value(_metric("acetate"), molar["g/L"], molar["mM"], 10.0)
