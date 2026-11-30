"""Loader for the published recovery fixtures under ``tests/fixtures/published_closures``.

Each source is a directory holding a ``NOTICE`` and a ``fixtures.toml``. A fixture is
refused unless it names the publication and locator, every printed input term with its
unit, role, reconciliation stage and coefficient provenance, and every printed recovery
with its own stage, locator and denominator convention (#2522 decision 8). Printed
numbers stay strings as printed, so their last digit and their unit survive.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

FIXTURE_ROOT = Path(__file__).parent / "fixtures" / "published_closures"

USES = frozenset({"arithmetic", "convention", "coverage"})
STAGES = frozenset({"before_reconciliation", "after_reconciliation", "not_stated"})
ELEMENTS = frozenset({"carbon", "nitrogen", "electrons"})
GOING_IN_ROLES = frozenset({"start", "delivered"})
STAYED_AND_LEFT_ROLES = frozenset({"accumulated", "withdrawn", "removed"})
ROLES = GOING_IN_ROLES | STAYED_AND_LEFT_ROLES | {"carbon_dioxide", "oxygen"}
COEFFICIENT_KINDS = frozenset({"formula", "composition", "assumption", "element_unit"})
SIGNS = frozenset({"amounts", "net_signed"})
CARBON_DIOXIDE_SIDES = frozenset({"output", "netted", "absent"})
OXYGEN_SIDES = frozenset({"output", "absent"})
RECOVERY_UNITS = {"%": Decimal(100), "fraction": Decimal(1)}
TOTAL_GROUPS = frozenset({"going_in", "stayed_and_left"})


class FixtureRefused(ValueError):
    """A closure fixture lacks a required field or holds a value the rule does not admit."""

    def __init__(self, origin: str, field: str, reason: str):
        super().__init__(f"{origin}: {field}: {reason}")
        self.origin = origin
        self.field = field
        self.reason = reason


@dataclass(frozen=True)
class Coefficient:
    """Amount of one element per unit of a printed term, and where that number comes from."""

    value: Decimal
    kind: str
    source: str


@dataclass(frozen=True)
class Term:
    """One printed input term of a fixture.

    Attributes:
        amount: The printed value as an amount on its role's side, in the printed unit.
        half_digit: Half of the last printed digit, zero for an exact basis term.
    """

    name: str
    printed: str
    unit: str
    role: str
    stage: str
    locator: str
    exact: bool
    amount: Decimal
    half_digit: Decimal
    coefficients: Mapping[str, Coefficient]


@dataclass(frozen=True)
class Convention:
    """What a recovery counts as going in, and the side carbon dioxide and oxygen are on."""

    going_in: str
    carbon_dioxide: str
    oxygen: str


@dataclass(frozen=True)
class Recovery:
    """A recovery as the source prints it, kept apart from the input terms."""

    element: str
    printed: str
    unit: str
    stage: str
    locator: str
    convention: Convention

    @property
    def ratio(self) -> Decimal:
        """Return the printed recovery as a ratio."""
        return Decimal(self.printed) / RECOVERY_UNITS[self.unit]

    @property
    def half_digit(self) -> Decimal:
        """Return half of the printed recovery's last digit, as a ratio."""
        return _half_digit(self.printed) / RECOVERY_UNITS[self.unit]


@dataclass(frozen=True)
class Total:
    """A total the source prints for one side of the balance."""

    group: str
    printed: str
    unit: str
    stage: str
    locator: str


@dataclass(frozen=True)
class ElementTerm:
    """A term's amount and its coefficient for one element, in the printed unit."""

    name: str
    amount: Decimal
    coefficient: Decimal
    half_digit: Decimal
    unit: str


@dataclass(frozen=True)
class GroupedTerms:
    """A fixture's terms for one recovery, grouped the way a closure reads them."""

    going_in: tuple[ElementTerm, ...]
    stayed_and_left: tuple[ElementTerm, ...]
    oxygen: tuple[ElementTerm, ...]


@dataclass(frozen=True)
class ClosureFixture:
    """One published recovery with its printed inputs, convention and permitted use."""

    id: str
    publication: str
    link: str
    use: str
    organism: str
    condition: str
    locator: str
    sign: str
    not_covered: str | None
    terms: tuple[Term, ...]
    totals: tuple[Total, ...]
    recoveries: tuple[Recovery, ...]

    def grouped(self, recovery: Recovery) -> GroupedTerms:
        """Return the terms for ``recovery`` as going in, stayed and left, and oxygen.

        A netted carbon dioxide term goes in with its sign turned, so it is taken
        from the input; on the output side it counts with what stayed and left.
        """
        going_in: list[ElementTerm] = []
        stayed_and_left: list[ElementTerm] = []
        oxygen: list[ElementTerm] = []
        for term in self.terms:
            entry = ElementTerm(
                term.name,
                term.amount,
                term.coefficients[recovery.element].value,
                term.half_digit,
                term.unit,
            )
            if term.role in GOING_IN_ROLES:
                going_in.append(entry)
            elif term.role == "oxygen":
                oxygen.append(entry)
            elif term.role == "carbon_dioxide" and recovery.convention.carbon_dioxide == "netted":
                going_in.append(replace(entry, amount=-entry.amount))
            else:
                stayed_and_left.append(entry)
        return GroupedTerms(tuple(going_in), tuple(stayed_and_left), tuple(oxygen))


def load_closure_fixtures(root: Path = FIXTURE_ROOT) -> tuple[ClosureFixture, ...]:
    """Return every fixture of every source directory under ``root``.

    Raises:
        FixtureRefused: If any source or fixture breaks the rule, or two share an id.
    """
    fixtures: list[ClosureFixture] = []
    for directory in sorted(path for path in root.iterdir() if path.is_dir()):
        fixtures.extend(load_source(directory))
    seen: set[str] = set()
    for fixture in fixtures:
        if fixture.id in seen:
            raise FixtureRefused(str(root), "id", f"{fixture.id!r} is used twice")
        seen.add(fixture.id)
    return tuple(fixtures)


def closure_fixture(fixture_id: str, root: Path = FIXTURE_ROOT) -> ClosureFixture:
    """Return the fixture named ``fixture_id``.

    Raises:
        KeyError: If no fixture has that id.
    """
    for fixture in load_closure_fixtures(root):
        if fixture.id == fixture_id:
            return fixture
    raise KeyError(fixture_id)


def load_source(directory: Path) -> tuple[ClosureFixture, ...]:
    """Return the fixtures of one source directory.

    Raises:
        FixtureRefused: If the directory has no ``NOTICE`` or its fixtures break the rule.
    """
    origin = str(directory)
    if not (directory / "NOTICE").is_file():
        raise FixtureRefused(origin, "NOTICE", "every source needs a NOTICE")
    with (directory / "fixtures.toml").open("rb") as stream:
        document = tomllib.load(stream)
    return parse_source(document, origin)


def parse_source(document: Mapping[str, object], origin: str) -> tuple[ClosureFixture, ...]:
    """Return the fixtures of one parsed ``fixtures.toml``.

    Raises:
        FixtureRefused: If a required field is missing, a key is unknown or a value is
            outside the rule.
    """
    reader = _Reader(document, origin, "")
    reader.only({"publication", "link", "fixture"})
    publication = reader.text("publication")
    link = reader.text("link")
    return tuple(_fixture(entry, publication, link) for entry in reader.tables("fixture"))


def _fixture(reader: _Reader, publication: str, link: str) -> ClosureFixture:
    reader.only(
        {
            "id",
            "use",
            "organism",
            "condition",
            "locator",
            "sign",
            "not_covered",
            "term",
            "total",
            "recovery",
        }
    )
    use = reader.choice("use", USES)
    sign = reader.choice("sign", SIGNS)
    recoveries = tuple(_recovery(entry) for entry in reader.tables("recovery"))
    elements = {recovery.element for recovery in recoveries}
    terms = tuple(_term(entry, sign, elements) for entry in reader.tables("term"))
    totals = tuple(_total(entry) for entry in reader.tables("total", required=False))
    not_covered = reader.text("not_covered") if use == "coverage" else None
    if use != "coverage" and "not_covered" in reader.data:
        raise reader.refuse("not_covered", "only a coverage fixture names what is not covered")
    _check_terms(reader, terms, recoveries)
    if use == "convention":
        _check_conventions(reader, recoveries)
    return ClosureFixture(
        id=reader.text("id"),
        publication=publication,
        link=link,
        use=use,
        organism=reader.text("organism"),
        condition=reader.text("condition"),
        locator=reader.text("locator"),
        sign=sign,
        not_covered=not_covered,
        terms=terms,
        totals=totals,
        recoveries=recoveries,
    )


def _term(reader: _Reader, sign: str, elements: set[str]) -> Term:
    reader.only({"name", "printed", "unit", "role", "stage", "locator", "exact"} | ELEMENTS)
    printed = reader.text("printed")
    value = reader.number("printed")
    role = reader.choice("role", ROLES)
    taken_up = role in GOING_IN_ROLES or role == "oxygen"
    amount = Decimal(0) - value if sign == "net_signed" and taken_up else value
    if amount < 0:
        raise reader.refuse("printed", f"{printed} is negative on the side its role puts it")
    exact = reader.flag("exact")
    coefficients = {}
    for element in sorted(elements):
        coefficient = reader.table(element)
        coefficient.only({"coefficient", "kind", "source"})
        coefficients[element] = Coefficient(
            coefficient.number("coefficient"),
            coefficient.choice("kind", COEFFICIENT_KINDS),
            coefficient.text("source"),
        )
    return Term(
        name=reader.text("name"),
        printed=printed,
        unit=reader.text("unit"),
        role=role,
        stage=reader.choice("stage", STAGES),
        locator=reader.text("locator"),
        exact=exact,
        amount=amount,
        half_digit=Decimal(0) if exact else _half_digit(printed),
        coefficients=coefficients,
    )


def _recovery(reader: _Reader) -> Recovery:
    reader.only(
        {
            "element",
            "printed",
            "unit",
            "stage",
            "locator",
            "going_in",
            "carbon_dioxide",
            "oxygen",
        }
    )
    reader.number("printed")
    return Recovery(
        element=reader.choice("element", ELEMENTS),
        printed=reader.text("printed"),
        unit=reader.choice("unit", RECOVERY_UNITS),
        stage=reader.choice("stage", STAGES),
        locator=reader.text("locator"),
        convention=Convention(
            going_in=reader.text("going_in"),
            carbon_dioxide=reader.choice("carbon_dioxide", CARBON_DIOXIDE_SIDES),
            oxygen=reader.choice("oxygen", OXYGEN_SIDES),
        ),
    )


def _total(reader: _Reader) -> Total:
    reader.only({"group", "printed", "unit", "stage", "locator"})
    reader.number("printed")
    return Total(
        group=reader.choice("group", TOTAL_GROUPS),
        printed=reader.text("printed"),
        unit=reader.text("unit"),
        stage=reader.choice("stage", STAGES),
        locator=reader.text("locator"),
    )


def _check_terms(
    reader: _Reader,
    terms: Sequence[Term],
    recoveries: Sequence[Recovery],
) -> None:
    names = [term.name for term in terms]
    for name in names:
        if names.count(name) > 1:
            raise reader.refuse("term", f"{name!r} is listed twice")
    roles = {term.role for term in terms}
    if not roles & GOING_IN_ROLES:
        raise reader.refuse("term", "no term goes in")
    for recovery in recoveries:
        convention = recovery.convention
        if (convention.carbon_dioxide == "absent") == ("carbon_dioxide" in roles):
            raise reader.refuse(
                "recovery.carbon_dioxide",
                f"{convention.carbon_dioxide!r} does not match the carbon dioxide terms",
            )
        if (convention.oxygen == "absent") == ("oxygen" in roles):
            raise reader.refuse(
                "recovery.oxygen",
                f"{convention.oxygen!r} does not match the oxygen terms",
            )


def _check_conventions(reader: _Reader, recoveries: Sequence[Recovery]) -> None:
    for element in {recovery.element for recovery in recoveries}:
        conventions = {
            recovery.convention for recovery in recoveries if recovery.element == element
        }
        if len(conventions) < 2:
            raise reader.refuse(
                "recovery",
                f"a convention check needs two conventions for {element}",
            )


def _half_digit(printed: str) -> Decimal:
    return Decimal(5).scaleb(int(Decimal(printed).as_tuple().exponent) - 1)


class _Reader:
    def __init__(self, data: object, origin: str, path: str):
        if not isinstance(data, Mapping):
            raise FixtureRefused(origin, path or "document", "expected a table")
        self.data: Mapping[str, object] = data
        self.origin = origin
        self.path = path

    def refuse(self, key: str, reason: str) -> FixtureRefused:
        return FixtureRefused(self.origin, self._field(key), reason)

    def _field(self, key: str) -> str:
        return f"{self.path}.{key}" if self.path else key

    def _get(self, key: str) -> object:
        if key not in self.data:
            raise self.refuse(key, "missing")
        return self.data[key]

    def only(self, keys: set[str] | frozenset[str]) -> None:
        for key in self.data:
            if key not in keys:
                raise self.refuse(key, "unknown field")

    def text(self, key: str) -> str:
        value = self._get(key)
        if not isinstance(value, str) or not value.strip():
            raise self.refuse(key, f"{value!r} is not a non-empty string")
        return value

    def number(self, key: str) -> Decimal:
        value = self.text(key)
        try:
            number = Decimal(value)
        except InvalidOperation:
            raise self.refuse(key, f"{value!r} is not a decimal number") from None
        if not number.is_finite():
            raise self.refuse(key, f"{value!r} is not finite")
        return number

    def choice(self, key: str, allowed: Mapping[str, object] | frozenset[str]) -> str:
        value = self.text(key)
        if value not in allowed:
            raise self.refuse(key, f"{value!r} is not one of {sorted(allowed)}")
        return value

    def flag(self, key: str) -> bool:
        value = self.data.get(key, False)
        if not isinstance(value, bool):
            raise self.refuse(key, f"{value!r} is not true or false")
        return value

    def table(self, key: str) -> _Reader:
        return _Reader(self._get(key), self.origin, self._field(key))

    def tables(self, key: str, *, required: bool = True) -> list[_Reader]:
        if key not in self.data and not required:
            return []
        value = self._get(key)
        if not isinstance(value, list) or not value:
            raise self.refuse(key, "expected a non-empty array of tables")
        return [
            _Reader(entry, self.origin, f"{self._field(key)}[{index}]")
            for index, entry in enumerate(value)
        ]
