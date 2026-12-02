"""Independent pilot conversion checks and refusal of ambiguous catalogue meanings."""

from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.core.digests import ASCII_COMPACT_FINITE_STR, canonical_digest
from app.models.domain import MeasurementType, Unit, UnitAlias
from app.schemas.catalogue_readiness import ConversionExpectation, PilotCataloguePlan
from app.services.catalogue_readiness import catalogue_snapshot, validate_pilot_catalogue
from app.services.pilot_catalogue_plans import canonical_plan


def _unit(symbol, *, parent=None, factor=None, offset=None):
    unit = Unit(
        id=uuid4(),
        symbol=symbol,
        name=symbol,
        unit_type="test",
        base_unit_id=parent.id if parent else None,
    )
    unit.base_unit = parent
    unit.set_conversion_factor(factor)
    unit.set_conversion_offset(offset)
    return unit


def _metric(code, target=None):
    return MeasurementType(
        id=uuid4(),
        code=code,
        name=code,
        data_type="numeric",
        default_unit_id=target.id if target else None,
        is_active=True,
        is_reviewed=True,
        current_version=1,
    )


def _plan(metrics, units, aliases=(), *, approvals=None):
    return PilotCataloguePlan(
        schema_version=2,
        expected_catalogue_digest=catalogue_snapshot(metrics, units, aliases, (), ())[
            "catalogue_digest"
        ],
        reviewer="Fixture scientist",
        reviewed_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
        metrics=approvals
        or [
            dict(
                metric_id=metric.id,
                canonical_unit_id=metric.default_unit_id,
                absent_unit="withhold",
                source_unit_ids=[],
                rationale="Explicit synthetic fixture",
            )
            for metric in metrics
        ],
    )


def _codes(report):
    return {issue["code"] for issue in report["issues"]}


def test_pilot_checks_exact_mass_and_affine_temperature_oracles():
    grams = _unit("g/L")
    milligrams = _unit("mg/L", parent=grams, factor=Fraction(1, 1000))
    celsius = _unit("°C")
    fahrenheit = _unit("°F", parent=celsius, factor=Fraction(5, 9), offset=Fraction(-160, 9))
    metrics, units = (
        [_metric("product", grams), _metric("temperature", celsius)],
        [grams, milligrams, celsius, fahrenheit],
    )
    approvals = [
        dict(
            metric_id=metric.id,
            canonical_unit_id=target.id,
            absent_unit="withhold",
            source_unit_ids=[source.id],
            rationale="Independently specified textbook conversion",
            conversions=[
                dict(source_unit_id=source.id, input_value=given, expected_value=expected)
            ],
        )
        for metric, target, source, given, expected in [
            (metrics[0], grams, milligrams, "1000", "1"),
            (metrics[1], celsius, fahrenheit, "68", "20"),
        ]
    ]
    plan = _plan(metrics, units, approvals=approvals)
    report = validate_pilot_catalogue(plan, metrics, units, [], (), ())
    assert report["ready"]
    assert report["checked_conversions"] == 2
    assert report["definitions"]["units"]
    plan.metrics[1].conversions[0].expected_value = "21"
    assert _codes(validate_pilot_catalogue(plan, metrics, units, [], (), ())) == {
        "conversion_fixture_mismatch"
    }


@pytest.mark.parametrize("same_meaning", [True, False])
def test_normalized_symbol_and_shadowed_alias_collisions_compare_exact_meaning(same_meaning):
    root = _unit("g/L")
    micro = _unit("µg/L", parent=root, factor=Fraction(1, 1_000_000))
    competing = _unit("other", parent=root, factor=Fraction(1, 1_000_000 if same_meaning else 1000))
    aliases = [UnitAlias(id=uuid4(), alias=" μg/L ", unit_id=competing.id)]
    metric = _metric("product", micro)
    units = [root, micro, competing]
    report = validate_pilot_catalogue(
        _plan([metric], units, aliases), [metric], units, aliases, (), ()
    )
    assert report["ready"] is same_meaning
    assert _codes(report) == (set() if same_meaning else {"ambiguous_unit_symbol"})


def test_case_distinct_symbols_do_not_collide():
    units = [_unit("mS"), _unit("ms")]
    metric = _metric("conductivity", units[0])
    assert validate_pilot_catalogue(_plan([metric], units), [metric], units, [], (), ())["ready"]


@pytest.mark.parametrize(
    "defect,code",
    [
        ("cycle", "unit_cycle"),
        ("parent", "unit_missing"),
        ("zero", "unit_factor_missing"),
        ("missing", "unit_factor_missing"),
        ("denominator", "invalid_ratio"),
        ("unreduced", "invalid_ratio"),
        ("offset", "invalid_ratio"),
    ],
)
def test_all_consumed_chain_steps_are_validated_even_for_identity_targets(defect, code):
    root = _unit("root")
    target = _unit("target", parent=root, factor=Fraction(2))
    if defect == "cycle":
        root.base_unit_id = target.id
        root.set_conversion_factor(Fraction(1))
    elif defect == "parent":
        target.base_unit_id = uuid4()
    elif defect == "zero":
        target.set_conversion_factor(Fraction(0))
    elif defect == "missing":
        target.set_conversion_factor(None)
    elif defect == "denominator":
        target.conversion_factor_denominator = 0
    elif defect == "unreduced":
        target.conversion_factor_numerator, target.conversion_factor_denominator = 4, 2
    else:
        target.conversion_offset_numerator, target.conversion_offset_denominator = 1, None
    metric = _metric("value", target)
    units = [root, target]
    assert code in _codes(
        validate_pilot_catalogue(_plan([metric], units), [metric], units, [], (), ())
    )


@pytest.mark.parametrize("changed", ["basis", "alias", "ratio"])
def test_approval_pins_qualifiers_aliases_and_exact_ratios(changed):
    root = _unit("g/L")
    unit = _unit("mg/L", parent=root, factor=Fraction(1, 1000))
    metric = _metric("product", unit)
    alias = UnitAlias(id=uuid4(), alias="mg per L", unit_id=unit.id)
    plan = _plan([metric], [root, unit], [alias])
    if changed == "basis":
        metric.basis = "dry_weight"
    elif changed == "alias":
        alias.alias = "mg / L"
    else:
        unit.set_conversion_factor(Fraction(1, 100))
    assert "catalogue_changed" in _codes(
        validate_pilot_catalogue(plan, [metric], [root, unit], [alias], (), ())
    )


def test_a_dimensionless_approval_is_refused_naming_its_value():
    target = _unit("pH")
    metric = _metric("ph", target)
    payload = _plan([metric], [target]).model_dump(mode="json")
    approval = payload["metrics"][0]
    del approval["absent_unit"]
    approval.update(canonical_unit_id=None, dimensionless=True)
    with pytest.raises(ValidationError) as refused:
        PilotCataloguePlan.model_validate(payload)
    [error] = [
        error
        for error in refused.value.errors()
        if error["type"] == "dimensionless_approval_removed"
    ]
    assert f"Approval {metric.id} carries dimensionless=True" in error["msg"]


def test_every_approval_names_a_canonical_unit_and_its_absent_unit_rule():
    metric = _metric("ph")
    approval = dict(
        metric_id=metric.id,
        canonical_unit_id=None,
        absent_unit="withhold",
        source_unit_ids=[],
        rationale="No unit to name",
    )
    with pytest.raises(ValidationError, match="canonical_unit_id"):
        _plan([metric], [], approvals=[approval])
    target = _unit("pH")
    approval.update(canonical_unit_id=target.id, absent_unit="assume")
    with pytest.raises(ValidationError, match="absent_unit"):
        _plan([metric], [target], approvals=[approval])


def test_incompatible_source_is_not_a_contextual_conversion():
    target, source = _unit("g/L"), _unit("mol/L")
    metric = _metric("product", target)
    plan = _plan(
        [metric],
        [target, source],
        approvals=[
            dict(
                metric_id=metric.id,
                canonical_unit_id=target.id,
                absent_unit="withhold",
                source_unit_ids=[source.id],
                rationale="Fixture must be refused",
            )
        ],
    )
    assert "incompatible_source_unit" in _codes(
        validate_pilot_catalogue(plan, [metric], [target, source], [], (), ())
    )


@pytest.mark.parametrize("value", ["NaN", "Infinity", "five", "1e999", "1e-999", True, 1.0])
def test_conversion_expectations_reject_invalid_or_coerced_values(value):
    with pytest.raises(ValidationError):
        ConversionExpectation(source_unit_id=uuid4(), input_value=value, expected_value="1")


def test_snapshot_is_order_independent_and_plan_versions_are_strict():
    units = [_unit("A"), _unit("B")]
    metrics = [_metric("A", units[0]), _metric("B", units[1])]
    assert catalogue_snapshot(metrics, units, [], (), ()) == catalogue_snapshot(
        metrics[::-1], units[::-1], [], (), ()
    )
    payload = _plan(metrics, units).model_dump()
    payload["schema_version"] = True
    with pytest.raises(ValidationError):
        PilotCataloguePlan.model_validate(payload)


def test_catalogue_and_plan_digest_encoding_stays_pinned():
    value = {
        "unicode": "μg/L",
        "zero": -0.0,
        "one": 1e20,
        "decimal": Decimal("1.20"),
        "id": UUID(int=1),
        "when": datetime(2026, 9, 11, tzinfo=timezone.utc),
        "nested": [None, True, {"b": 2, "a": 1}],
    }
    assert (
        canonical_digest(value, ASCII_COMPACT_FINITE_STR)
        == "fc742c0a493790b1e59eeff145290bb1c30d6ca35b8efe1085ce9095bb7e9036"
    )
    plan = PilotCataloguePlan(
        schema_version=2,
        expected_catalogue_digest="0" * 64,
        reviewer="Fixture μ",
        reviewed_at=datetime(2026, 9, 11, tzinfo=timezone.utc),
        metrics=[
            dict(
                metric_id=UUID(int=1),
                canonical_unit_id=UUID(int=2),
                absent_unit="adopt_canonical",
                source_unit_ids=[],
                rationale="Fixture",
            )
        ],
    )
    payload, digest = canonical_plan(plan)
    assert payload == plan.model_dump(mode="json")
    assert digest == "097ccb6aafb056c0f65885aaf6e2a63c80082f91e3d278b3f1400ac09ec56d25"
    assert canonical_digest(payload, ASCII_COMPACT_FINITE_STR) == digest
    with pytest.raises(ValueError, match="Out of range float values"):
        canonical_digest({"value": float("nan")}, ASCII_COMPACT_FINITE_STR)


def test_rate_relation_pins_approval_and_legacy_catalogue_bytes():
    from app.models.domain import ScientificRateUnit
    from app.schemas.catalogue_readiness import RateApproval, RateUnitPin
    from app.schemas.scientific_specs import ScientificSpecV1
    from app.services.pilot_catalogue_plans import plan_admission_refusal

    basis, output = _unit("basis"), _unit("result")
    metric = _metric("growth", basis)
    units = [basis, output]
    legacy = _plan([metric], units)
    before = canonical_plan(legacy)
    assert "rate_units" not in before[0] and "rate_approvals" not in before[0]["metrics"][0]
    assert (
        canonical_plan(PilotCataloguePlan.model_validate_json(legacy.model_dump_json())) == before
    )
    rate = RateApproval(
        fit="linear",
        input_basis={"unit_id": basis.id},
        output_unit_id=output.id,
        rationale="Reviewed difference per hour",
    )
    approval = legacy.metrics[0].model_copy(update={"rate_approvals": [rate]})
    pin = RateUnitPin(output_unit_id=output.id, numerator_unit_id=basis.id)
    plan = legacy.model_copy(update={"metrics": [approval], "rate_units": [pin]})
    relation = ScientificRateUnit(**pin.model_dump())
    assert validate_pilot_catalogue(plan, [metric], units, [], (), (), rate_units=[relation])[
        "ready"
    ]
    assert (
        catalogue_snapshot([metric], units, [], (), ())["catalogue_digest"]
        == before[0]["expected_catalogue_digest"]
    )
    assert "rate_unit_changed" in _codes(
        validate_pilot_catalogue(plan, [metric], units, [], (), ())
    )
    spec = ScientificSpecV1.model_validate(
        {
            "input": {"metric_id": metric.id, "source_kind": "measurements"},
            "calculation": {
                "method": "rate:v1",
                "parameters": {"input_basis": {"unit_id": basis.id}},
            },
            "output": {"unit_id": output.id},
        }
    )
    assert plan_admission_refusal(plan.model_dump(mode="json"), spec=spec) is None
    assert plan_admission_refusal(legacy.model_dump(mode="json"), spec=spec) == "rate_not_approved"
    bad = plan.model_dump(mode="json")
    bad["rate_units"][0]["numerator_unit_id"] = None
    assert plan_admission_refusal(bad, spec=spec) == "rate_unit_incompatible"
    with pytest.raises(ValidationError):
        PilotCataloguePlan.model_validate_json(
            plan.model_copy(update={"rate_units": []}).model_dump_json()
        )


def test_rate_structure_and_mixed_log_sources_are_explicit():
    from app.schemas.catalogue_readiness import RateApproval, RateUnitPin
    from app.services.scientific_rate_units import (
        log_chain_compatible,
        rate_approval_error,
        validate_rate_units,
    )

    basis, output = _unit("basis"), _unit("inverse")
    safe = _unit("safe", parent=basis, factor=Fraction(2))
    shifted = _unit("shifted", parent=basis, factor=Fraction(2), offset=Fraction(5))
    negative = _unit("negative", parent=basis, factor=Fraction(-1))
    units = {u.id: u for u in [basis, output, safe, shifted, negative]}
    approval = _plan([_metric("growth", basis)], list(units.values())).metrics[0]
    approval.source_unit_ids = [safe.id, shifted.id, negative.id]
    rate = RateApproval(
        fit="log_linear",
        input_basis={"unit_id": basis.id},
        output_unit_id=output.id,
        rationale="Reviewed ratio-scale basis",
    )
    pin = RateUnitPin(output_unit_id=output.id, numerator_unit_id=None)
    assert rate_approval_error(rate, approval, pin, units) is None
    assert [u for u in approval.source_unit_ids if log_chain_compatible(u, units)] == [safe.id]
    assert [u for u in approval.source_unit_ids if not log_chain_compatible(u, units)] == [
        shifted.id,
        negative.id,
    ]
    assert (
        rate_approval_error(
            rate.model_copy(
                update={"input_basis": rate.input_basis.model_copy(update={"unit_id": shifted.id})}
            ),
            approval,
            pin,
            units,
        )
        == "log_unit_incompatible"
    )
    validate_rate_units([pin], units)
    with pytest.raises(ValueError, match="numerator.*rate"):
        validate_rate_units([pin.model_copy(update={"numerator_unit_id": output.id})], units)
    with pytest.raises(ValueError, match="root unit"):
        validate_rate_units([pin.model_copy(update={"output_unit_id": safe.id})], units)
    with pytest.raises(ValueError, match="numerator.*rate"):
        validate_rate_units(
            [pin, RateUnitPin(output_unit_id=basis.id, numerator_unit_id=output.id)], units
        )
