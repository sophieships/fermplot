# Reactor closure

**Status:** Pure module, 2026-11-27. `services/scientific_closure.py` calls it for a
`closure:v1` spec (`scientific-specifications.md`, "Closures"); no route, job or stored
result uses it.

`backend/app/services/reactor_elements.py` closes carbon, nitrogen and electrons over one
run. It reads the species balances of `services/reactor_balance.py` (`reactor-balance.md`)
and the compositions of `core/composition.py`, and it has no interpolation, integration or
interval rule of its own.

## Inputs

`element_closure(record, species, element, start, end, *, absent, max_bracket_gap_hours)`
takes:

- the run's `ReactorRecord`;
- `species`: one `ClosureEntry` per species code, with its composition (a formula or
  element fractions) and, for an unassayed species, whether the cells use it: `yes`, `no`
  or `not_known`;
- the element: `carbon`, `nitrogen` or `electrons`;
- `absent`: the species the caller declares absent, such as oxygen in an anaerobic run.

The caller gives every composition; the module looks nothing up. Net oxygen uptake is the
delivered series of the species `oxygen`, and net carbon dioxide release is the removed
series of the species `carbon_dioxide`. Both are signed net exchange across the vessel
(`reactor-balance.md`, "Counters").

## Weights

`w` is the moles of the element per gram of a species. For carbon and nitrogen it comes
from the formula or the element fraction. For electrons it is the degree of reduction per
gram, which counts against CO2, H2O, NH3, phosphate and sulfate, so these weigh nothing.
In an electron closure oxygen weighs nothing too, and its uptake is a term of its own.
An electron closure for a run that uses nitrate as its nitrogen source needs a
different oxidation reference. This calculation uses `NH3` as its nitrogen reference.

A species with `w` of 0 holds none of the element. A species whose composition does not
state the element is **not counted**: element fractions without it, and for electrons
every element-fraction composition and every formula with an element of no fixed
valence. It is left out of every sum, and the result lists the grams that went in
(`not_counted`). An uncounted species can change the amount formed or consumed.

## The convention

Element closure uses the net-conversion basis. Calculate a signed net term for each
counted species. Add the positive terms to get the amount formed. Add the magnitudes of
the negative terms to get the amount consumed.

    net term   = w · (end + withdrawn + removed − start − delivered)
    closure    = formed / consumed
    unaccounted = consumed − formed

The carbon dioxide removed term is outlet minus inlet. Carbon dioxide released counts
as formed carbon. Carbon dioxide taken up counts as consumed carbon. For electrons, add
a separate signed net term of 4 mol of electrons per mole of net oxygen uptake
(`oxygen_mol`). Oxygen uptake counts as formed. Oxygen release counts as consumed.
Resolution converts the inputs of every [gas form](reactor-gas.md#inputs) to their
calculation units before the gas exchange enters these terms.

Withhold the ratio with `too_little_consumed_to_judge` when the amount consumed is zero
or below 5 % of `in`. The result still gives the signed unaccounted amount in moles of
the element. A positive amount can indicate a by-product nobody measured. A negative
amount can indicate an uncounted source or an overestimated term.

The inventory sums are `in` (start plus delivered), `out` (withdrawn plus removed, with
signed `oxygen_mol` for electrons), and `accumulated` (end). The signed unaccounted amount
also equals `in − out − accumulated`.

`element_closure_from_terms(terms, *, net_oxygen_uptake_mol, left_out_mol)` does the same
arithmetic on terms already in moles of the element, so a published ledger is checked
with no run.

## Interval

Each element is closed on its own, with one `species_balances` call for the species that
hold it: those with `w` other than 0, those not counted, and for electrons `oxygen`. Only
species with a concentration decide the interval. A species that holds none of an element
does not narrow that element's interval, and its refusals do not refuse it, so one run can
close electrons while carbon is refused.

The result keeps the inventory sums and the five terms of each counted species in moles
of the element (`terms`). `through_run` holds the closure
from the first shared time to each later one, each from its own `species_balances` call,
so each is a value or a refusal.

## Unassayed ingredients

An unassayed species that the cells use (`yes`) counts as used up. It enters `in` with its
opening amount and its deliveries over the interval. The opening amount includes all
initial charges and deliveries that the first reading already reflects.
Its end and withdrawn amounts, which the balance reports as unknown, count as 0. That is
a stated assumption, not a missing term. `unassayed_share` is the share of `in` from these
species.

An unassayed species that the cells do not use (`no`) or may not use (`not_known`), such
as a buffer or an antifoam, goes in and stays in, so it is left out of `in` and of
`accumulated`. `closure_if_used` and `unaccounted_if_used_mol` count it in `in` and use
its signed net term. The 5 % rule applies to these adjusted amounts. `left_out`
lists each such ingredient with its grams, its moles of the element and its share of
`in`. Those below 0.5 % of `in` are summed in one line, `minor_ingredients`. A stock's
solvent is an ingredient like any other.

## Coverage

A result is **complete** when it counts every term its element requires, and **partial**
otherwise. Carbon requires net carbon dioxide release, electrons require net oxygen
uptake, and nitrogen requires no gas term. A required term is counted when its species is
listed and the record holds its series (removed for `carbon_dioxide`, delivered for
`oxygen`). It is 0 when its species is declared absent, and missing otherwise. A partial
result computes its totals over the terms it counted and names
each missing species in `missing_terms`. The carbon closure of an aerated run with no
off-gas record is then the closure of the liquid alone. Sampling counted as
`not_supplied` does not make a result partial; `withdrawal_source` reports it.

## Volume and basis

The closure reads a working volume of any declared source and names it (`volume_source`).
Each species that took part names its basis (`basis`): `liquid` when the record gives it
a liquid fraction, `broth` otherwise. The closure reads the terms the balance gives. It
sets no source for a liquid fraction and no rule for a species whose basis nobody
declared.

## Refusals

Every refusal of `species_balances` for the element's species, and `non_positive_input`:
an `in` that is not positive, with or without the left-out ingredients.

A species both listed and declared absent, a delivered series for carbon dioxide (its
removed term is already net of the inlet), an unassayed species that does not say whether
the cells use it, oxygen in an electron closure with no formula, and a term in moles that
is not a finite number are the caller's defect.

## Five streams

The closure counts five streams: start, end, delivered, withdrawn in samples and removed.
A continuous liquid outflow (chemostat effluent, a perfusion harvest, a cell bleed) is a
sixth stream. On a run declared `continuous` or `perfusion`, element and mass closure keep
the terms they counted and return `partial_coverage` with `liquid_outflow` in `missing_terms`.
Both methods report the declared `operation_mode`. They evaluate a run with no declaration
and report `operation_mode: null`.

In the pH 5 chemostat of Hakkaart et al. (2020), the inventory ratio for carbon is 96.7 %
with the effluent and 48.5 % without it. [Hakkaart et al.](https://doi.org/10.1002/bit.27210)

Mammalian cell culture is outside these closures and has no rule of its own: ingredients
nobody assays count as used up with their share reported, and a missing gas term makes
the result partial.

## Mass

`backend/app/services/reactor_mass.py` closes a vessel's broth mass over one interval on
the inventory basis. It compares the calculated end mass with the measured end mass. It
needs no assay and no species.

    calculated end mass = start mass + solutions delivered + net oxygen uptake
                          − net carbon dioxide release − sampled mass − other mass removed
    mass closure        = calculated end mass / measured end mass
    unaccounted mass    = calculated end mass − measured end mass

The unaccounted mass is signed, in grams, and sits beside the ratio. A positive amount
left by a way no term counts, such as evaporated water. A negative amount came from a
source no term counts. Net oxygen uptake and net carbon dioxide release are the signed
cumulative series of `reactor_gas.py` and enter as they are, never clipped.

In this example, the measured end mass is 1,403.2 g. With 20 g of evaporation omitted,
the calculated end mass is 1,423.2 g. Mass closure is `1,423.2 / 1,403.2 = 1.014253`,
with `+20 g` unaccounted. The same inputs give `1,520 / 1,540 = 0.987013` for
`(end + out) / (start + in)`.

**Inputs.**
`mass_closure(record, start, end, *, delivered_g, gas_exchange_g, absent, removed_g, density, max_bracket_gap_hours)`
takes the run's `ReactorRecord` for its volume and sampling, one cumulative mass delivered
per solution (feed, base, antifoam), the net exchange of `oxygen` and `carbon_dioxide` in
grams, the gases declared absent, and the cumulative other mass removed, which is where a
water-loss estimate enters. Every series is read at the interval's two ends with the
balance's online reader and its gap cap. A solution's total is a counter and may not fall
on any segment that overlaps the interval.

**Independent masses.** The start and end masses come from one source that does not
depend on the ledger being checked:

- a `weight_over_density` volume: the broth mass is the series, its tare already taken
  off by the caller;
- a `measured` ungassed volume times a density the caller gives in one of the three forms
  of `reactor-balance.md`.

A `controller` or `reconstructed` volume is calculated from the same additions and
withdrawals, so it closes by construction; it is refused with `end_mass_not_independent`.
A gassed level is `gassed_level`.

**Sampled mass** is sampled volume times broth density. A listed sample uses the density
at its time. Samples count in `[t0, t1)` because each mass reading precedes
the samples at its time. For a source declared `after`, it counts samples in `(t0, t1]`.
A sampled-volume channel is weighed through the interval, with every segment under the
gap cap. The density is the record's own on `weight_over_density` and the caller's on
`measured`. The result reports how sampling was counted (`withdrawal_source`).

**Coverage.** Net oxygen uptake and net carbon dioxide release are required terms. Each is
counted when given, 0 when declared absent, and missing otherwise; a missing term is left
out of the calculated end mass and named in `missing_terms`, and the result is partial.
Water that leaves with the gas counts only as other mass removed. Sampling counted as
`not_supplied` does not make the result partial.

**Refusals.** Every refusal of the balance's readers for the series read,
`no_volume_channel`, `non_positive_volume` for a start or end mass at or below 0,
`decreasing_counter` for a solution or sampled volume that falls, and
`end_mass_not_independent`. A gas other than oxygen or carbon dioxide, a gas given and
declared absent, a measured volume with no density, and a density or no scale reading on
a `weight_over_density` volume are the caller's defect.

### Balance method

`mass_closure:v1` is a version 2 balance method. Its `volume_source` declares the source.
On `weight_over_density`, the `vessel_mass` input is in grams and `tare_g` is required.
Declare zero for a scale that already reads broth mass. On `measured`, `volume` is in
liters and `volume_reading` declares what the probe reads. Either source requires a
`density` metric in g/L or a density declaration with a sourced `constant` or a measured
`g_per_l` and its `window`.

The `solutions` map gives one `cumulative_mass_delivered` input in grams for each named
solution. `sampled_volume` is a cumulative input in liters. `mass_removed` is a
`cumulative_amount_removed` input in grams. Supply net exchange with a `gas` form or
with signed cumulative `oxygen_uptake` and `carbon_dioxide_release` inputs in grams.
The method reads no species list or catalog formulas. An `all` window runs from the
first to the last admitted scale or volume reading. Every counted input must cover the
selected interval.

A gas form is read on the ledger's interval: its gap cap, coverage and divisor volume are
checked there only, as a closure checks them on its assay interval (`reactor-gas.md`,
"Clocks"). Its inlet and outlet mole fractions accept an explicit dimensionless identity.
A water or inert input that its outlet-flow method does not read supplies buckets for a
resolved acquisition, and its unresolved context or invalid readings do not refuse. An
`out_of_range` gas fraction or inlet line refusal names its `gas.<path>`; any other
refusal of the gas form names `gas`.

`evaluate_mass_closure` (`services/scientific_mass.py`) evaluates one run from the spec,
its inputs keyed as `spec_inputs` keys them, the metric facts of the role check, and the run
facts that supply its operation mode;
`evaluate_balance` refuses a mass closure as a caller defect. The balance result reports
input accounting and keeps the mass ledger under `mass_closure`, including the signed
unaccounted grams. A complete closure publishes
the ratio as its value. A partial closure returns `missing` with `partial_coverage` and
keeps its evidence. A ledger-derived volume returns `incompatible` with
`end_mass_not_independent`.
