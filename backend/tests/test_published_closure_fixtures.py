"""Published recovery fixtures (#2522 decisions 8 and 8a): the loader's rule and each fixture's arithmetic."""

import copy
import shutil
import tomllib
from decimal import Decimal

import pytest

from tests.published_closure_fixtures import (
    FIXTURE_ROOT,
    ElementTerm,
    FixtureRefused,
    GroupedTerms,
    closure_fixture,
    load_closure_fixtures,
    load_source,
    parse_source,
)

pytestmark = pytest.mark.reference


def _weighted(terms, shift=Decimal(0)):
    return sum(
        (
            (term.amount + shift * term.half_digit * Decimal(1).copy_sign(term.coefficient))
            * term.coefficient
            for term in terms
        ),
        Decimal(0),
    )


def _ratio(grouped: GroupedTerms) -> Decimal:
    return (_weighted(grouped.stayed_and_left) + _weighted(grouped.oxygen)) / _weighted(
        grouped.going_in
    )


def _envelope(grouped: GroupedTerms) -> tuple[Decimal, Decimal]:
    out = grouped.stayed_and_left + grouped.oxygen
    low = _weighted(out, Decimal(-1)) / _weighted(grouped.going_in, Decimal(1))
    high = _weighted(out, Decimal(1)) / _weighted(grouped.going_in, Decimal(-1))
    return low, high


def _recovery(fixture, element, carbon_dioxide=None):
    return next(
        recovery
        for recovery in fixture.recoveries
        if recovery.element == element
        and carbon_dioxide in (None, recovery.convention.carbon_dioxide)
    )


ARITHMETIC = {
    ("formate_syngas_2024_t1_co50_rpm800_carbon", "carbon"): (
        "1.0564202334630",
        "1.0495145631068",
        "1.0633528265107",
    ),
    ("formate_syngas_2024_t2_co50_control_carbon", "carbon"): (
        "1.0536585365854",
        "1.0450121654501",
        "1.0623471882641",
    ),
    # Out = 116.022464769231 +/- 0.0005 * (214.651890109890 + 26.808 + 26.786).
    # In = 121.849732 +/- 0.0005 * (462.880 + 1.318).
    # Bounds = 115.888341824176 / 122.081831 and 116.156587714286 / 121.617633.
    ("lameiras_2017_carbon_d059", "carbon"): ("0.9521766101975", "0.949267724", "0.955096599"),
    # Out = 197.939516476190 +/- 0.0005 * (222.208798534799 + 26.863 + 26.786).
    # In = 214.920620 +/- 0.0005 * (462.880 + 24.070).
    # Bounds = 197.801587576923 / 215.164095 and 198.077445375458 / 214.677145.
    ("lameiras_2017_carbon_d110", "carbon"): ("0.9209889515310", "0.919305740", "0.922675981"),
    ("stone_1994_ferm08", "carbon"): ("1.061253", "1.05948", "1.06303"),
    ("stone_1994_ferm09", "carbon"): ("1.000000", "0.99831", "1.00169"),
    ("stone_1994_ferm13", "carbon"): ("0.907666", "0.90628", "0.90905"),
    ("hakkaart_2020_ph3_ammonium_chemostat", "nitrogen"): ("1.012658", "0.99371", "1.03185"),
    ("hakkaart_2020_ph3_ammonium_retentostat", "nitrogen"): ("1.058824", "1.01449", "1.10448"),
    ("taymaz_nikerel_2009_4l", "carbon"): ("0.961271", "0.95958", "0.96296"),
    ("taymaz_nikerel_2009_4l", "electrons"): ("0.974282", "0.97257", "0.97600"),
    ("taymaz_nikerel_2009_0_5l", "carbon"): ("0.954701", "0.95305", "0.95635"),
    ("taymaz_nikerel_2009_0_5l", "electrons"): ("0.959808", "0.95814", "0.96148"),
    ("quiros_2013_240_16", "carbon"): ("0.997", "0.9945", "0.9995"),
    ("quiros_2013_240_28", "carbon"): ("0.994", "0.9915", "0.9965"),
    ("quiros_2013_280_16", "carbon"): ("0.998", "0.9955", "1.0005"),
    ("quiros_2013_280_28", "carbon"): ("0.996", "0.9935", "0.9985"),
}


def test_every_arithmetic_recovery_has_hand_checked_numbers():
    loaded = {
        (fixture.id, recovery.element)
        for fixture in load_closure_fixtures()
        if fixture.use == "arithmetic"
        for recovery in fixture.recoveries
    }
    assert loaded == set(ARITHMETIC)


def test_last_digit_envelope_includes_rounding_of_subtracted_terms():
    grouped = GroupedTerms(
        going_in=(ElementTerm("input", Decimal("10"), Decimal("1"), Decimal("0"), "mmol C"),),
        stayed_and_left=(
            ElementTerm("output", Decimal("1.2"), Decimal("2"), Decimal("0.05"), "mmol"),
            ElementTerm("deduction", Decimal("0.3"), Decimal("-3"), Decimal("0.05"), "mmol"),
        ),
        oxygen=(),
    )
    # (1.2 * 2 - 0.3 * 3) / 10 = 0.15, with radius 0.05 * (2 + 3) / 10 = 0.025.
    assert _envelope(grouped) == (Decimal("0.125"), Decimal("0.175"))


@pytest.mark.parametrize(("fixture_id", "element"), sorted(ARITHMETIC))
def test_printed_inputs_give_the_printed_recovery_inside_the_last_digit_envelope(
    fixture_id, element
):
    expected, expected_low, expected_high = (
        Decimal(value) for value in ARITHMETIC[(fixture_id, element)]
    )
    fixture = closure_fixture(fixture_id)
    recovery = _recovery(fixture, element)
    grouped = fixture.grouped(recovery)
    low, high = _envelope(grouped)
    assert _ratio(grouped) == pytest.approx(expected, abs=Decimal("5e-7"))
    assert (low, high) == pytest.approx((expected_low, expected_high), abs=Decimal("5e-6"))
    assert low <= recovery.ratio <= high


@pytest.mark.parametrize(
    ("fixture_id", "going_in", "stayed_and_left", "unaccounted"),
    [
        ("stone_1994_ferm08", "290.6", "308.4", "-17.8"),
        ("stone_1994_ferm09", "295.6", "295.6", "0.0"),
        ("stone_1994_ferm13", "344.4", "312.6", "31.8"),
    ],
)
def test_printed_terms_sum_to_the_printed_totals(
    fixture_id, going_in, stayed_and_left, unaccounted
):
    fixture = closure_fixture(fixture_id)
    grouped = fixture.grouped(fixture.recoveries[0])
    sums = {
        "going_in": sum(term.amount for term in grouped.going_in),
        "stayed_and_left": sum(term.amount for term in grouped.stayed_and_left + grouped.oxygen),
    }
    assert {total.group: Decimal(total.printed) for total in fixture.totals} == sums
    assert sums == {"going_in": Decimal(going_in), "stayed_and_left": Decimal(stayed_and_left)}
    assert sums["going_in"] - sums["stayed_and_left"] == Decimal(unaccounted)
    assert {term.unit for term in fixture.terms} | {total.unit for total in fixture.totals} == {
        "g C"
    }


def test_stone_ferm08_inputs_and_terms_follow_its_printed_convention():
    fixture = closure_fixture("stone_1994_ferm08")
    grouped = fixture.grouped(fixture.recoveries[0])
    assert [term.amount for term in grouped.going_in] == [
        Decimal(v) for v in ("8.7", "219.7", "4.6", "4.6", "53.0")
    ]
    assert [term.amount for term in grouped.stayed_and_left] == [
        Decimal(v) for v in ("216.7", "19.1", "8.1", "5.1", "59.4")
    ]
    assert grouped.oxygen == ()
    assert {term.stage for term in fixture.terms} == {"before_reconciliation"}
    assert fixture.recoveries[0].printed == "106.1"


def test_kerkhof_sst9_gives_each_printed_number_under_its_own_carbon_dioxide_convention():
    fixture = closure_fixture("kerkhof_2024_sst9")
    netted = fixture.grouped(_recovery(fixture, "carbon", "netted"))
    output = fixture.grouped(_recovery(fixture, "carbon", "output"))
    assert _weighted(output.stayed_and_left) == Decimal("0.571462")
    assert _weighted(output.going_in) == Decimal("0.481473")
    assert _ratio(netted) == pytest.approx(Decimal("1.269317675085369"), abs=Decimal("1e-9"))
    assert _ratio(output) == pytest.approx(Decimal("1.186904"), abs=Decimal("5e-7"))


def test_kerkhof_sst29_reproduces_its_carbon_and_electron_cells_and_names_what_is_not_covered():
    fixture = closure_fixture("kerkhof_2024_sst29")
    carbon = _ratio(fixture.grouped(_recovery(fixture, "carbon")))
    electrons = _ratio(fixture.grouped(_recovery(fixture, "electrons")))
    assert carbon == pytest.approx(Decimal("1.42958934151354"), abs=Decimal("1e-9"))
    assert electrons == pytest.approx(Decimal("1.556866900098553"), abs=Decimal("1e-9"))
    assert "carbon monoxide" in fixture.not_covered


@pytest.mark.parametrize("fixture_id", ["kerkhof_2024_sst9", "kerkhof_2024_sst29"])
def test_workbook_fixtures_match_every_recovery_to_its_printed_digits(fixture_id):
    fixture = closure_fixture(fixture_id)
    for recovery in fixture.recoveries:
        tolerance = max(recovery.half_digit, Decimal("1e-9"))
        assert abs(_ratio(fixture.grouped(recovery)) - recovery.ratio) <= tolerance


def _stone_document():
    with (FIXTURE_ROOT / "stone_1994" / "fixtures.toml").open("rb") as stream:
        return tomllib.load(stream)


def _at(document, path):
    target = document
    for key in path[:-1]:
        target = target[key]
    return target


@pytest.mark.parametrize(
    ("path", "field"),
    [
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
    ],
)
def test_loader_refuses_a_fixture_lacking_a_field(path, field):
    document = _stone_document()
    assert parse_source(copy.deepcopy(document), "stone")[0].id == "stone_1994_ferm08"
    del _at(document, path)[path[-1]]
    with pytest.raises(FixtureRefused) as refused:
        parse_source(document, "stone")
    assert (refused.value.field, refused.value.reason) == (field, "missing")


@pytest.mark.parametrize(
    ("path", "value", "field"),
    [
        (("fixture", 0, "term", 0, "printed"), 8.7, "fixture[0].term[0].printed"),
        (("fixture", 0, "term", 0, "stage"), "reconciled", "fixture[0].term[0].stage"),
        (("fixture", 0, "recovery", 0, "printed"), "about 106", "fixture[0].recovery[0].printed"),
        (("fixture", 0, "use"), "tolerance", "fixture[0].use"),
        (("fixture", 0, "use"), "coverage", "fixture[0].not_covered"),
        (("fixture", 0, "use"), "convention", "fixture[0].recovery"),
        (("fixture", 0, "sign"), "net_signed", "fixture[0].term[0].printed"),
        (
            ("fixture", 0, "recovery", 0, "carbon_dioxide"),
            "absent",
            "fixture[0].recovery.carbon_dioxide",
        ),
        (("fixture", 0, "term", 0, "stgae"), "before_reconciliation", "fixture[0].term[0].stgae"),
    ],
)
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
        "stone_1994_ferm08",
        "stone_1994_ferm09",
        "stone_1994_ferm13",
    ]
