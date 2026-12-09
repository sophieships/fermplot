"""Close carbon, nitrogen and electrons over a run's species balances.

Each element is closed on its own, over the interval ``species_balances`` gives the
species that hold it. Series in canonical units in, a value or a closed refusal out; no
database (``docs/contracts/reactor-closure.md``).
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum

from app.core.composition import (
    Composition,
    Formula,
    electrons_per_gram,
    element_moles_per_gram,
    molar_mass,
)
from app.services.balance.kernel.balance import species_balances
from app.services.balance.kernel.balance_results import SpeciesBalance
from app.services.balance.kernel.reading import assay_clocks, shared_times
from app.services.balance.kernel.record import (
    ReactorRecord,
    SpeciesSort,
    VolumeSource,
    WithdrawalSource,
    require_number,
)
from app.services.balance.kernel.refusals import Refusal, RefusalReason

OXYGEN = "oxygen"
CARBON_DIOXIDE = "carbon_dioxide"

_ELECTRONS_PER_OXYGEN = 4
_MIN_CONSUMED_SHARE = 0.05
_MINOR_SHARE = 0.005


class Element(StrEnum):
    """What a closure counts; electrons are counted by the degree of reduction."""

    CARBON = "carbon"
    NITROGEN = "nitrogen"
    ELECTRONS = "electrons"


class UsedByCells(StrEnum):
    """Whether the cells use up an ingredient nobody assays."""

    YES = "yes"
    NO = "no"
    NOT_KNOWN = "not_known"


class Coverage(StrEnum):
    """Whether a closure counts every term its element requires."""

    COMPLETE = "complete"
    PARTIAL = "partial"


class Basis(StrEnum):
    """What a species' concentration is per litre of."""

    BROTH = "broth"
    LIQUID = "liquid"


_SYMBOLS = {Element.CARBON: "C", Element.NITROGEN: "N"}
REQUIRED_GAS = {Element.CARBON: CARBON_DIOXIDE, Element.ELECTRONS: OXYGEN}


def _finite(value: float, name: str) -> None:
    require_number(value, name)
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


@dataclass(frozen=True, slots=True)
class ClosureEntry:
    """One species' composition and, for a species nobody assays, whether the cells use it."""

    composition: Composition
    used_by_cells: UsedByCells | None = None

    def __post_init__(self) -> None:
        """Store ``used_by_cells`` as its enum, so a misspelt value fails here."""
        if self.used_by_cells is not None:
            object.__setattr__(self, "used_by_cells", UsedByCells(self.used_by_cells))


@dataclass(frozen=True, slots=True)
class ElementTerms:
    """One species' five terms in moles of the element."""

    start_mol: float
    end_mol: float
    delivered_mol: float
    withdrawn_mol: float
    removed_mol: float

    def __post_init__(self) -> None:
        """Reject a term that is not a finite number."""
        for name in ("start_mol", "end_mol", "delivered_mol", "withdrawn_mol", "removed_mol"):
            _finite(getattr(self, name), name)


@dataclass(frozen=True, slots=True)
class ClosureTotals:
    """One closure's sums in moles of the element, with each ratio and its signed remainder.

    ``out_mol`` holds ``oxygen_mol``, the four moles of electrons per mole of net oxygen
    uptake. ``closure_if_used`` and ``unaccounted_if_used_mol`` also count ``left_out_mol``
    as gone in and eaten.
    """

    in_mol: float
    out_mol: float
    oxygen_mol: float
    accumulated_mol: float
    unaccounted_mol: float
    closure: float | None
    closure_withheld: RefusalReason | None
    left_out_mol: float
    closure_if_used: float | None
    closure_if_used_withheld: RefusalReason | None
    unaccounted_if_used_mol: float


@dataclass(frozen=True, slots=True)
class IngredientLine:
    """Unassayed ingredients left out of ``in``: their grams, element moles and share of ``in``."""

    species: tuple[str, ...]
    mass_g: float
    amount_mol: float
    share_of_in: float


@dataclass(frozen=True, slots=True)
class ClosureAt:
    """The closure from the first shared time to ``end_hours``."""

    end_hours: float
    totals: ClosureTotals | Refusal


@dataclass(frozen=True, slots=True)
class ElementClosure:
    """One element's closure over one shared interval, with every term it counted.

    ``terms`` holds the counted species and ``basis`` every species that took part.
    ``unassayed_share`` is the share of ``in`` from unassayed species counted as used up.
    ``left_out`` lists each unassayed ingredient the cells may not use, from 0.5 % of
    ``in``, and ``minor_ingredients`` sums the smaller ones. ``not_counted`` holds the grams
    that went in of each species whose content of the element is not stated.
    """

    element: Element
    start_hours: float
    end_hours: float
    totals: ClosureTotals
    terms: Mapping[str, ElementTerms]
    basis: Mapping[str, Basis]
    unassayed_share: float
    left_out: tuple[IngredientLine, ...]
    minor_ingredients: IngredientLine | None
    not_counted: Mapping[str, float]
    coverage: Coverage
    missing_terms: tuple[str, ...]
    through_run: tuple[ClosureAt, ...]
    withdrawal_source: WithdrawalSource
    volume_source: VolumeSource


def _closure_ratio(formed: float, consumed: float, went_in: float) -> float | None:
    if consumed <= 0 or consumed < _MIN_CONSUMED_SHARE * went_in:
        return None
    return formed / consumed


def element_closure_from_terms(
    terms: Mapping[str, ElementTerms],
    *,
    net_oxygen_uptake_mol: float = 0.0,
    left_out_mol: float | tuple[float, ...] = 0.0,
) -> ClosureTotals | Refusal:
    """Return the net-conversion closure of terms in moles of one element.

    ``in`` is the start and delivered terms, ``out`` the withdrawn and removed terms plus
    four moles per mole of the signed ``net_oxygen_uptake_mol``, which only an electron
    closure has, and ``accumulated`` the end terms. An ``in`` that is not positive, with
    or without ``left_out_mol``, is refused. A tuple keeps each left-out ingredient's
    signed element content separate.

    Raises:
        ValueError: the uptake or the left-out amount is not a finite number.
    """
    _finite(net_oxygen_uptake_mol, "net_oxygen_uptake_mol")
    left_out = left_out_mol if isinstance(left_out_mol, tuple) else (left_out_mol,)
    for amount in left_out:
        _finite(amount, "left_out_mol")
    rows = terms.values()
    oxygen = _ELECTRONS_PER_OXYGEN * net_oxygen_uptake_mol
    went_in = math.fsum(mol for row in rows for mol in (row.start_mol, row.delivered_mol))
    left = math.fsum([oxygen, *(mol for r in rows for mol in (r.withdrawn_mol, r.removed_mol))])
    stayed = math.fsum(row.end_mol for row in rows)
    omitted = math.fsum(left_out)
    if_used = went_in + omitted
    if went_in <= 0 or if_used <= 0:
        return Refusal(RefusalReason.NON_POSITIVE_INPUT)
    net = [oxygen]
    net.extend(
        math.fsum((r.end_mol, r.withdrawn_mol, r.removed_mol, -r.start_mol, -r.delivered_mol))
        for r in rows
    )
    formed = math.fsum(amount for amount in net if amount > 0)
    consumed = math.fsum(-amount for amount in net if amount < 0)
    closure = _closure_ratio(formed, consumed, went_in)
    formed_if_used = formed + math.fsum(-mol for mol in left_out if mol < 0)
    consumed_if_used = consumed + math.fsum(mol for mol in left_out if mol > 0)
    closure_if_used = _closure_ratio(formed_if_used, consumed_if_used, if_used)
    withheld = RefusalReason.TOO_LITTLE_CONSUMED_TO_JUDGE
    return ClosureTotals(
        in_mol=went_in,
        out_mol=left,
        oxygen_mol=oxygen,
        accumulated_mol=stayed,
        unaccounted_mol=consumed - formed,
        closure=closure,
        closure_withheld=withheld if closure is None else None,
        left_out_mol=omitted,
        closure_if_used=closure_if_used,
        closure_if_used_withheld=withheld if closure_if_used is None else None,
        unaccounted_if_used_mol=consumed_if_used - formed_if_used,
    )


@dataclass(frozen=True, slots=True)
class _Weighed:
    terms: dict[str, ElementTerms]
    unassayed_mol: float
    left_out: dict[str, tuple[float, float]]
    not_counted: dict[str, float]
    net_oxygen_uptake_mol: float

    def totals(self) -> ClosureTotals | Refusal:
        return element_closure_from_terms(
            self.terms,
            net_oxygen_uptake_mol=self.net_oxygen_uptake_mol,
            left_out_mol=tuple(mol for _, mol in self.left_out.values()),
        )


class _Closure:
    def __init__(
        self,
        record: ReactorRecord,
        species: Mapping[str, ClosureEntry],
        element: Element,
        gap: float,
    ) -> None:
        self.record, self.entries, self.element, self.gap = record, species, element, gap
        self.weights = _closure_weights(species, element)
        self.names = list(self.weights)
        self.oxygen_g_per_mol: float | None = None
        if element is Element.ELECTRONS and OXYGEN in species:
            formula = species[OXYGEN].composition
            if not isinstance(formula, Formula):
                raise ValueError("oxygen's net uptake is read in moles through its formula")
            self.oxygen_g_per_mol = molar_mass(formula)

    def balances(self, start: float, end: float) -> Mapping[str, SpeciesBalance] | Refusal:
        gap = self.gap
        return species_balances(self.record, self.names, start, end, max_bracket_gap_hours=gap)

    def weigh(self, balances: Mapping[str, SpeciesBalance]) -> _Weighed:
        terms: dict[str, ElementTerms] = {}
        left_out: dict[str, tuple[float, float]] = {}
        not_counted: dict[str, float] = {}
        unassayed: list[float] = []
        uptake = 0.0
        for name, balance in balances.items():
            grams_in = balance.start_amount_g + balance.delivered_g
            end_g, withdrawn_g = balance.end_amount_g or 0.0, balance.withdrawn_g or 0.0
            weight = self.weights[name]
            if name == OXYGEN and self.oxygen_g_per_mol is not None:
                stayed = end_g + withdrawn_g + balance.removed_g
                uptake = (grams_in - stayed) / self.oxygen_g_per_mol
            elif weight is None:
                not_counted[name] = grams_in
            elif self.record.sorts.get(name) is not SpeciesSort.UNASSAYED:
                terms[name] = _terms(balance, weight, end_g, withdrawn_g)
            elif self.entries[name].used_by_cells is UsedByCells.YES:
                terms[name] = _terms(balance, weight, end_g, withdrawn_g)
                unassayed.append(weight * grams_in)
            else:
                left_out[name] = (grams_in, weight * grams_in)
        return _Weighed(terms, math.fsum(unassayed), left_out, not_counted, uptake)

    def through_run(self, start: float, end: float) -> tuple[ClosureAt, ...]:
        shared = shared_times(assay_clocks(self.record, self.names, start, end).values())
        return tuple(ClosureAt(time, self.totals_to(start, time)) for time in shared[1:])

    def totals_to(self, start: float, end: float) -> ClosureTotals | Refusal:
        balances = self.balances(start, end)
        return balances if isinstance(balances, Refusal) else self.weigh(balances).totals()

    def missing(self, absent: Collection[str]) -> tuple[str, ...]:
        required = REQUIRED_GAS.get(self.element)
        if required is None or required in absent:
            return ()
        held = self.record.delivered_g if required == OXYGEN else self.record.removed_g
        return () if required in self.entries and required in held else (required,)


def _closure_weights(
    species: Mapping[str, ClosureEntry], element: Element
) -> dict[str, float | None]:
    return {
        name: weight
        for name, entry in species.items()
        if (weight := element_weight(entry.composition, element)) != 0
    }


def closure_assay_times(
    record: ReactorRecord,
    species: Mapping[str, ClosureEntry],
    element: Element,
    start: float,
    end: float,
) -> list[float]:
    """Return the closure's shared assay clock before weighing any ledger terms."""
    clocks = assay_clocks(record, list(_closure_weights(species, element)), start, end)
    return shared_times(clocks.values())


def element_closure(
    record: ReactorRecord,
    species: Mapping[str, ClosureEntry],
    element: Element,
    start_hours: float,
    end_hours: float,
    *,
    absent: Collection[str],
    max_bracket_gap_hours: float,
) -> ElementClosure | Refusal:
    """Return one element's closure over the interval the species that hold it share.

    A species whose composition holds none of the element takes no part. For electrons,
    ``oxygen`` weighs nothing, and its signed net uptake is its own net term.
    An unassayed species counts as used up when the cells use it and
    is left out of ``in`` otherwise. Carbon requires the removed series of
    ``carbon_dioxide`` and electrons the delivered series of ``oxygen``: listed with it,
    declared in ``absent``, or named in ``missing_terms``.

    Raises:
        ValueError: a bound or the gap is not a number or the bounds are reversed; a
            species is listed and declared absent; carbon dioxide has a delivered series;
            an unassayed species does not say whether the cells use it; or oxygen in an
            electron closure has no formula.
    """
    element = Element(element)
    _check(record, species, absent)
    closure = _Closure(record, species, element, max_bracket_gap_hours)
    balances = closure.balances(start_hours, end_hours)
    if isinstance(balances, Refusal):
        return balances
    weighed = closure.weigh(balances)
    totals = weighed.totals()
    if isinstance(totals, Refusal):
        return totals
    first = next(iter(balances.values()))
    lines = [
        IngredientLine((name,), grams, mol, mol / totals.in_mol)
        for name, (grams, mol) in weighed.left_out.items()
    ]
    minor = [line for line in lines if line.share_of_in < _MINOR_SHARE]
    missing = closure.missing(absent) + record.missing_outflow_terms
    return ElementClosure(
        element=element,
        start_hours=first.start_hours,
        end_hours=first.end_hours,
        totals=totals,
        terms=weighed.terms,
        basis={
            name: Basis.LIQUID if name in record.liquid_fractions else Basis.BROTH
            for name in balances
        },
        unassayed_share=weighed.unassayed_mol / totals.in_mol,
        left_out=tuple(line for line in lines if line.share_of_in >= _MINOR_SHARE),
        minor_ingredients=_summed(minor, totals.in_mol) if minor else None,
        not_counted=weighed.not_counted,
        coverage=Coverage.PARTIAL if missing else Coverage.COMPLETE,
        missing_terms=missing,
        through_run=closure.through_run(first.start_hours, first.end_hours),
        withdrawal_source=first.withdrawal_source,
        volume_source=first.volume_source,
    )


def _check(
    record: ReactorRecord, species: Mapping[str, ClosureEntry], absent: Collection[str]
) -> None:
    if both := sorted(species.keys() & set(absent)):
        raise ValueError(f"listed and declared absent: {', '.join(both)}")
    if CARBON_DIOXIDE in record.delivered_g:
        raise ValueError("carbon dioxide's removed term is net of the inlet: none is delivered")
    for name, entry in species.items():
        if record.sorts.get(name) is SpeciesSort.UNASSAYED and entry.used_by_cells is None:
            raise ValueError(f"unassayed species {name!r} does not say whether the cells use it")


def element_weight(composition: Composition, element: Element) -> float | None:
    """Return moles of the element per gram, or None when the composition cannot be weighed."""
    if element is Element.ELECTRONS:
        return electrons_per_gram(composition)
    return element_moles_per_gram(composition, _SYMBOLS[element])


def _terms(
    balance: SpeciesBalance, weight: float, end_g: float, withdrawn_g: float
) -> ElementTerms:
    return ElementTerms(
        start_mol=weight * balance.start_amount_g,
        end_mol=weight * end_g,
        delivered_mol=weight * balance.delivered_g,
        withdrawn_mol=weight * withdrawn_g,
        removed_mol=weight * balance.removed_g,
    )


def _summed(lines: list[IngredientLine], in_mol: float) -> IngredientLine:
    amount = math.fsum(line.amount_mol for line in lines)
    return IngredientLine(
        tuple(name for line in lines for name in line.species),
        math.fsum(line.mass_g for line in lines),
        amount,
        amount / in_mol,
    )
