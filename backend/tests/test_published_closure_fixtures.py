"""Published recovery fixtures (#2522 decisions 8 and 8a): the loader's rule and each fixture's arithmetic."""

import copy
import shutil
import tomllib
from decimal import Decimal

import pytest

from tests.published_closure_fixtures import (
    FIXTURE_ROOT,
    FixtureRefused,
    GroupedTerms,
    closure_fixture,
    load_closure_fixtures,
    load_source,
    parse_source,
)


def _weighted(terms, shift=Decimal(0)):
    return sum(((term.amount + shift * term.half_digit) * term.coefficient for term in terms), Decimal(0))


def _ratio(grouped: GroupedTerms) -> Decimal:
    return (_weighted(grouped.stayed_and_left) + _weighted(grouped.oxygen)) / _weighted(grouped.going_in)


def _envelope(grouped: GroupedTerms) -> tuple[Decimal, Decimal]:
    out = grouped.stayed_and_left + grouped.oxygen
    low = _weighted(out, Decimal(-1)) / _weighted(grouped.going_in, Decimal(1))
    high = _weighted(out, Decimal(1)) / _weighted(grouped.going_in, Decimal(-1))
    return low, high


def _recovery(fixture, element, carbon_dioxide=None):
    return next(
        recovery for recovery in fixture.recoveries
        if recovery.element == element
        and carbon_dioxide in (None, recovery.convention.carbon_dioxide)
    )


ARITHMETIC = {
    ("stone_1994_ferm08", "carbon"): ("1.061253", "1.05948", "1.06303"),
    ("stone_1994_ferm09", "carbon"): ("1.000000", "0.99831", "1.00169"),
    ("stone_1994_ferm13", "carbon"): ("0.907666", "0.90628", "0.90905"),
}


def test_every_arithmetic_recovery_has_hand_checked_numbers():
    loaded = {
        (fixture.id, recovery.element)
        for fixture in load_closure_fixtures() if fixture.use == "arithmetic"
        for recovery in fixture.recoveries
    }
    assert loaded == set(ARITHMETIC)


@pytest.mark.parametrize(("fixture_id", "element"), sorted(ARITHMETIC))
def test_printed_inputs_give_the_printed_recovery_inside_the_last_digit_envelope(fixture_id, element):
    expected, expected_low, expected_high = (Decimal(value) for value in ARITHMETIC[(fixture_id, element)])
    fixture = closure_fixture(fixture_id)
    recovery = _recovery(fixture, element)
    grouped = fixture.grouped(recovery)
    low, high = _envelope(grouped)
    assert _ratio(grouped) == pytest.approx(expected, abs=Decimal("5e-7"))
    assert (low, high) == pytest.approx((expected_low, expected_high), abs=Decimal("5e-6"))
    assert low <= recovery.ratio <= high


@pytest.mark.parametrize(("fixture_id", "going_in", "stayed_and_left", "unaccounted"), [
    ("stone_1994_ferm08", "290.6", "308.4", "-17.8"),
    ("stone_1994_ferm09", "295.6", "295.6", "0.0"),
    ("stone_1994_ferm13", "344.4", "312.6", "31.8"),
])
def test_printed_terms_sum_to_the_printed_totals(fixture_id, going_in, stayed_and_left, unaccounted):
    fixture = closure_fixture(fixture_id)
    grouped = fixture.grouped(fixture.recoveries[0])
    sums = {
        "going_in": sum(term.amount for term in grouped.going_in),
        "stayed_and_left": sum(term.amount for term in grouped.stayed_and_left + grouped.oxygen),
    }
    assert {total.group: Decimal(total.printed) for total in fixture.totals} == sums
    assert sums == {"going_in": Decimal(going_in), "stayed_and_left": Decimal(stayed_and_left)}
    assert sums["going_in"] - sums["stayed_and_left"] == Decimal(unaccounted)
    assert {term.unit for term in fixture.terms} | {total.unit for total in fixture.totals} == {"g C"}


def test_stone_ferm08_inputs_and_terms_follow_its_printed_convention():
    fixture = closure_fixture("stone_1994_ferm08")
    grouped = fixture.grouped(fixture.recoveries[0])
    assert [term.amount for term in grouped.going_in] == [Decimal(v) for v in ("8.7", "219.7", "4.6", "4.6", "53.0")]
    assert [term.amount for term in grouped.stayed_and_left] == [
        Decimal(v) for v in ("216.7", "19.1", "8.1", "5.1", "59.4")
    ]
    assert grouped.oxygen == ()
    assert {term.stage for term in fixture.terms} == {"before_reconciliation"}
    assert fixture.recoveries[0].printed == "106.1"


def _stone_document():
    with (FIXTURE_ROOT / "stone_1994" / "fixtures.toml").open("rb") as stream:
        return tomllib.load(stream)


def _at(document, path):
    target = document
    for key in path[:-1]:
        target = target[key]
    return target


@pytest.mark.parametrize(("path", "field"), [
    (("publication",), "publication"),
    (("link",), "link"),
    (("fixture", 0, "id"), "fixture[0].id"),
    (("fixture", 0, "use"), "fixture[0].use"),
    (("fixture", 0, "locator"), "fixture[0].locator"),
    (("fixture", 0, "sign"), "fixture[0].sign"),
    (("fixture", 0, "term"), "fixture[0].term"),
    (("fixture", 0, "recovery"), "fixture[0].recovery"),
    (("fixture", 0, "term", 1, "printed"), "fixture[0].term[1].printed"),
    (("fixture", 0, "term", 1, "unit"), "fixture[0].term[1].unit"),
    (("fixture", 0, "term", 1, "role"), "fixture[0].term[1].role"),
    (("fixture", 0, "term", 1, "stage"), "fixture[0].term[1].stage"),
    (("fixture", 0, "term", 1, "locator"), "fixture[0].term[1].locator"),
    (("fixture", 0, "term", 1, "carbon"), "fixture[0].term[1].carbon"),
    (("fixture", 0, "term", 1, "carbon", "kind"), "fixture[0].term[1].carbon.kind"),
    (("fixture", 0, "term", 1, "carbon", "source"), "fixture[0].term[1].carbon.source"),
    (("fixture", 0, "recovery", 0, "printed"), "fixture[0].recovery[0].printed"),
    (("fixture", 0, "recovery", 0, "unit"), "fixture[0].recovery[0].unit"),
    (("fixture", 0, "recovery", 0, "stage"), "fixture[0].recovery[0].stage"),
    (("fixture", 0, "recovery", 0, "locator"), "fixture[0].recovery[0].locator"),
    (("fixture", 0, "recovery", 0, "going_in"), "fixture[0].recovery[0].going_in"),
    (("fixture", 0, "recovery", 0, "carbon_dioxide"), "fixture[0].recovery[0].carbon_dioxide"),
    (("fixture", 0, "recovery", 0, "oxygen"), "fixture[0].recovery[0].oxygen"),
    (("fixture", 0, "total", 0, "stage"), "fixture[0].total[0].stage"),
])
def test_loader_refuses_a_fixture_lacking_a_field(path, field):
    document = _stone_document()
    assert parse_source(copy.deepcopy(document), "stone")[0].id == "stone_1994_ferm08"
    del _at(document, path)[path[-1]]
    with pytest.raises(FixtureRefused) as refused:
        parse_source(document, "stone")
    assert (refused.value.field, refused.value.reason) == (field, "missing")


@pytest.mark.parametrize(("path", "value", "field"), [
    (("fixture", 0, "term", 0, "printed"), 8.7, "fixture[0].term[0].printed"),
    (("fixture", 0, "term", 0, "stage"), "reconciled", "fixture[0].term[0].stage"),
    (("fixture", 0, "recovery", 0, "printed"), "about 106", "fixture[0].recovery[0].printed"),
    (("fixture", 0, "use"), "tolerance", "fixture[0].use"),
    (("fixture", 0, "use"), "coverage", "fixture[0].not_covered"),
    (("fixture", 0, "use"), "convention", "fixture[0].recovery"),
    (("fixture", 0, "sign"), "net_signed", "fixture[0].term[0].printed"),
    (("fixture", 0, "recovery", 0, "carbon_dioxide"), "absent", "fixture[0].recovery.carbon_dioxide"),
    (("fixture", 0, "term", 0, "stgae"), "before_reconciliation", "fixture[0].term[0].stgae"),
])
def test_loader_refuses_a_value_outside_the_rule(path, value, field):
    document = _stone_document()
    _at(document, path)[path[-1]] = value
    with pytest.raises(FixtureRefused) as refused:
        parse_source(document, "stone")
    assert refused.value.field == field


def test_loader_refuses_a_source_without_a_notice(tmp_path):
    source = tmp_path / "stone_1994"
    source.mkdir()
    shutil.copy(FIXTURE_ROOT / "stone_1994" / "fixtures.toml", source / "fixtures.toml")
    with pytest.raises(FixtureRefused) as refused:
        load_source(source)
    assert refused.value.field == "NOTICE"
    shutil.copy(FIXTURE_ROOT / "stone_1994" / "NOTICE", source / "NOTICE")
    assert [fixture.id for fixture in load_source(source)] == [
        "stone_1994_ferm08", "stone_1994_ferm09", "stone_1994_ferm13",
    ]
