# Reactor closure

**Status:** Pure module, 2026-11-27. `services/balance/evaluator/closure.py` calls it for a
`closure:v1` spec (`scientific-specifications.md`, "Closures"); no route, job or stored
result uses it.

`backend/app/services/balance/kernel/elements.py` closes carbon, nitrogen and electrons over one
run. It reads the species balances of `services/balance/kernel/balance.py` (`reactor-balance.md`)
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
or below 5 % of `in`. The consumed amount can be a small difference between large
measurements, so its relative uncertainty can be large. For example, take one species
with 210 mol in, 200 mol out and none left at the end. Independent 1 % standard
uncertainties on in and out give about 3 mol of uncertainty in the 10 mol consumed. The result still gives the signed unaccounted amount in moles
of the element. A positive amount can indicate a by-product nobody measured. A negative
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

`backend/app/services/balance/kernel/mass.py` closes a vessel's broth mass over one interval on
the inventory basis. It compares the calculated end mass with the measured end mass. It
needs no assay and no species.

    calculated end mass = start mass + solutions delivered + net oxygen uptake
                          − net carbon dioxide release − samples − partial harvests − evaporation
    mass closure        = calculated end mass / measured end mass
    unaccounted mass    = calculated end mass − measured end mass

The unaccounted mass is signed, in grams, and sits beside the ratio. A positive amount
left by a way no term counts, such as evaporated water. A negative amount came from a
source no term counts. Net oxygen uptake and net carbon dioxide release are the signed
cumulative series of `balance/kernel/gas.py` and enter as they are, never clipped.

In this example, the measured end mass is 1,403.2 g. With 20 g of evaporation omitted,
the calculated end mass is 1,423.2 g. Mass closure is `1,423.2 / 1,403.2 = 1.014253`,
with `+20 g` unaccounted. The same inputs give `1,520 / 1,540 = 0.987013` for
`(end + out) / (start + in)`.

The ledger follows the total-mass form of the unsteady-state material balance in
Doran, [*Bioprocess Engineering Principles*, 2nd ed., section 6.1](https://www.educate.elsevier.com/book/details/9780122208515).
Each stream crosses the vessel boundary once. A withdrawal from a well-mixed vessel
leaves at the broth density at the time of withdrawal.

| Term | Basis | When evidence is missing or incompatible |
| --- | --- | --- |
| Start and end masses | The run's tared broth-mass channel on `weight_over_density`, or ungassed `measured` volume times the run's declared density | No source or volume channel gives `no_volume_channel`. `controller` and `reconstructed` give `end_mass_not_independent`. A gassed level gives `gassed_level`. Measured volume with no declared density gives `broth_density_missing`. |
| Solutions | Weighed deliveries in grams, pumped deliveries in liters times the solution density, and stated in-run additions in `[t0, t1)`. Initial charges are already in the measured start mass. | A volumetric delivery or addition without solution density gives `solution_density_missing`. |
| Analytical samples | The `sampled_volume` channel when bound, or the run's listed analytical draws. Listed analytical draws count in `[t0, t1)` for `reading_before_sample` and `(t0, t1]` for `reading_after_sample`. | An analytical draw with no time or volume gives withdrawal source `not_supplied` when using the list, even when the ledger counts a harvest. |
| Partial harvests | The run's listed partial harvests count in `[t0, t1)` for `reading_before_sample` and `(t0, t1]` for `reading_after_sample`. | An untimed or otherwise uncounted partial harvest yields `partial_coverage` with `partial_harvest` in `missing_terms`. |
| Final harvest | The first timed final harvest ends the window. | The selected end applies when there is no timed final harvest. |
| Evaporation | The run's evaporation declaration, as cumulative grams or a rate in g/h | An undeclared term counts as zero. |
| Net oxygen uptake and carbon dioxide release | Signed cumulative grams, with zero for either gas declared absent | A missing gas term is named in `missing_terms` and yields `partial_coverage`. |

The online reader checks coverage and bracket gaps at the interval endpoints. A
solution's cumulative delivery and the sampled-volume channel must be nondecreasing.
The sampling channel is weighed through the interval, with every segment under the
gap cap. Start and end masses must be positive. A tared channel is required when the
run declares `weight_over_density`.

### Balance method

`mass_closure:v1` is implementation version 3. It reads volume, density, solutions,
evaporation and withdrawals from the run. The spec may supply `sampled_volume` in liters
and a `gas` form or cumulative `oxygen_uptake` and `carbon_dioxide_release` in grams.
An `all` window starts at the first admitted scale or volume reading and ends at
the last one or the first timed final harvest, whichever comes first.

A gas form is read on the ledger's interval: its gap cap, coverage and divisor volume are
checked there only, as a closure checks them on its assay interval (`reactor-gas.md`,
"Clocks"). Its inlet and outlet mole fractions accept an explicit dimensionless identity.
A water or inert input that its outlet-flow method does not read supplies buckets for a
resolved acquisition, and its unresolved context or invalid readings do not refuse. An
`out_of_range` gas fraction or inlet line refusal names its `gas.<path>`; any other
refusal of the gas form names `gas`.

`evaluate_balance_spec` builds the reactor record for mass closure from the run's
admitted channels and declarations using the shared vessel step. A complete closure
publishes the ratio. A partial closure returns `missing` with `partial_coverage` and
keeps the ledger under
`mass_closure`, including signed unaccounted grams. A missing measured broth
density returns `missing` with role `run.volume`.
