# Elemental and mass closures

Carbon, nitrogen, and electron closures (`closure:v1`) and total broth mass closure (`mass_closure:v1`) over a bioreactor interval. Element closures consume species balances from [Reactor material balances](reactor-balance.md) and catalog formulas without adding separate interpolation rules.

## Elemental closure

Each element (`carbon`, `nitrogen`, or `electrons`) is closed independently on the **net-conversion basis**.

### Elemental weights

Let `w` be moles of the element per gram of a species:

- **Carbon and nitrogen:** derived from the catalog formula or declared element mass fractions.
- **Electrons:** degree of reduction per gram, referenced to complete oxidation to CO₂, H₂O, NH₃, phosphate, and sulfate (`γ = 4C + H − 2O − 3N + 5P + 6S − charge`, plus fixed-valence contributions for K, Na, Mg, Ca, and Cl). Under this reference, CO₂, H₂O, NH₃, phosphate, sulfate, and O₂ carry `w = 0`; net O₂ uptake enters separately as `4 mol e⁻ / mol O₂`. Runs using nitrate as nitrogen source require a different oxidation reference and are outside this calculation.

Species with `w = 0` do not restrict the interval or refuse the closure. A species whose composition omits the element (including element-fraction compositions or variable-valence formulas for electrons) is excluded from sums and reported in `not_counted` with its input mass in grams.

### Equations and threshold

For each counted species, compute the signed net molar term:

```text
net_i       = w_i · (end_i + withdrawn_i + removed_i − start_i − delivered_i)
formed      = Σ max(net_i, 0)         (+ 4 · max(O₂_uptake_mol, 0) for electrons)
consumed    = Σ max(−net_i, 0)        (+ 4 · max(−O₂_uptake_mol, 0) for electrons)
closure     = formed / consumed
unaccounted = consumed − formed       (= in − out − accumulated)
```

Net CO₂ release (`outlet − inlet`) counts as formed carbon when positive and consumed carbon when negative. Net O₂ uptake counts as formed electron equivalents when positive and consumed when negative.

If `consumed ≤ 0` or `consumed < 0.05 · in`, the ratio is withheld (`too_little_consumed_to_judge`) because small differences between large fluxes carry high relative uncertainty (for example, `210 mol` in and `200 mol` out at 1% independent uncertainty yield `~3 mol` uncertainty on `10 mol` consumed). The signed `unaccounted` amount is still reported: positive values indicate unmeasured outputs; negative values indicate uncounted inputs or overestimated outputs.

*Stoichiometric reference.* `C₆H₁₂O₆ + 3.9 O₂ + 0.4 NH₃ → 2 CH₁.₈O₀.₅N₀.₂ + 4 CO₂ + 4.8 H₂O`. Per mole of glucose consumed, molar RQ is `4 / 3.9 = 1.025641`. Carbon closes at `(2 + 4) / 6 = 1`, and electrons close at `(8.4 + 15.6) / 24 = 1`. Both signed deficits are zero.

If the biomass measurement is low by `0.25 C-mol`, the deficits are `+0.25 mol C` and `+1.05 mol e⁻`. A measurement high by the same amount gives `−0.25 mol C` and `−1.05 mol e⁻`.

### Unassayed ingredients

- **`used_by_cells = yes`:** treated as completely consumed (`end = 0`, `withdrawn = 0`). Opening inventory (initial charges plus pre-interval deliveries) and interval deliveries enter `in`, reported as `unassayed_share`.
- **`used_by_cells = no` or `not_known`:** omitted from primary `in` and `accumulated` (for example, buffers or antifoam). Secondary metrics `closure_if_used` and `unaccounted_if_used_mol` include them under the same 5% consumption threshold. Ingredients below 0.5% of `in` aggregate into `minor_ingredients`.

### Coverage and five-stream boundary

A closure is **complete** when every required term for its element is present or explicitly declared absent (`carbon` requires net CO₂ release; `electrons` requires net O₂ uptake; `nitrogen` requires no gas term), and **partial** (`partial_coverage` with `missing_terms`) otherwise. Partial closures still return totals over counted terms. Unsupplied analytical sampling does not make a closure partial.

Elemental and mass closures account for five streams: start, end, delivered, withdrawn in samples/partial harvests, and gas removal. On runs declared `continuous` or `perfusion`, liquid effluent is an uncounted sixth stream; closures return `partial_coverage` with `liquid_outflow` in `missing_terms`.

*Literature reference.* In the pH 5 chemostat of [Hakkaart et al. (2020)](https://doi.org/10.1002/bit.27210), the carbon inventory ratio is `96.7%` with effluent and `48.5%` without it.

### Optional arithmetic receipt

**Arithmetic re-checked** describes an offline check of the primary ratio or its
withholding on a complete retained ledger. The [proof](../../verification/support/README.md#elemental-closure-receipts)
begins at the admitted molar terms. It does not establish measurement accuracy,
species selection, or coverage. Verification leaves the retained decision unchanged
and adds no live server badge.

Each stored binary64 term enters the witness as an exact fraction. For electrons,
`oxygen_mol` already includes four equivalents per mole of uptake. Divide it by
four to recover signed uptake. The exact publication rule is `20 · consumed ≥ in`
for positive input, including equality.

The replay also models the evaluator's [IEEE 754-2019](https://doi.org/10.1109/IEEESTD.2019.8766229)
binary64 arithmetic with rounding to nearest, ties to even. Round each species
net before summing positive and negative amounts separately, then round both
sums. Publish only for positive rounded consumption at least the rounded product
of binary64 `0.05` and rounded input. The reported deficit and any published ratio
must equal the binary64 difference and quotient of those rounded sums.

Bound the absolute deficit error by `2⁻⁵⁰ · (consumed + formed)` using the exact
amounts. This allows for rounding the nets, their sums and the subtraction even
when the two sums nearly cancel. The bound alone cannot excuse an edited report.

| Outcome | Meaning |
| --- | --- |
| `agreed` | The pin, witnesses, totals and report pass, and both publication decisions agree. |
| `boundary_rounding_ambiguous` | All checks pass, but the exact and binary64 decisions differ at 5%. |
| `mismatch` | The pin, witnesses, totals, error bound or binary64 report fails, including a flipped decision at the boundary. |

For example, with one consumed and one unchanged species, the amounts
`(0.01, 0.19)` mol yield a withheld ratio and `(0.13, 2.47)` mol a published
zero. Both decisions are ambiguous under exact replay of the stored terms.

## Total broth mass closure

Total mass closure (`mass_closure:v1`) follows the total-mass form of the unsteady-state material balance in [Doran, *Bioprocess Engineering Principles*, 2nd ed., section 6.1](https://www.educate.elsevier.com/book/details/9780122208515), on the **inventory basis** without requiring species assays:

```text
calculated_end_mass = start_mass + solutions_delivered + net_O₂_uptake
                      − net_CO₂_release − samples − partial_harvests − evaporation
mass_closure        = calculated_end_mass / measured_end_mass
unaccounted_mass    = calculated_end_mass − measured_end_mass
```

*Worked example.* If measured end mass is `1,403.2 g` and `20 g` of evaporation is omitted, `calculated_end_mass = 1,423.2 g`, giving `mass_closure = 1,423.2 / 1,403.2 = 1.014253` and `+20 g` unaccounted.

| Stream | Basis | Refusal or partial condition |
| --- | --- | --- |
| Start and end broth mass | Tared mass channel (`weight_over_density`) or ungassed `measured` volume times declared density | Missing volume → `no_volume_channel`; `controller` or `reconstructed` → `end_mass_not_independent`; gassed level → `gassed_level`; missing density → `broth_density_missing`. |
| Solutions | Weighed deliveries in grams, pumped deliveries times solution density, and in-run stated additions under the declared [event order](reactor-balance.md#clocks-event-ordering-and-gap-caps) (initial charges are already in start mass) | Volumetric delivery without density → `solution_density_missing`. |
| Analytical samples | `sampled_volume` channel or listed analytical draws under declared event order | Untimed or volumeless listed draw → `withdrawal_source: not_supplied`. |
| Partial and final harvests | Listed partial harvests under declared event order; first timed final harvest closes the window | Untimed partial harvest → `partial_coverage` (`partial_harvest`). |
| Evaporation | Declared cumulative grams or constant rate in `g/h` | Undeclared → `0`. |
| Gas exchange | Signed cumulative net O₂ uptake and CO₂ release in grams (`0` if declared absent) | Missing gas term → `partial_coverage`. |

Start and end broth masses must be positive. A complete mass closure publishes the ratio; a partial closure returns `missing` (`partial_coverage`) while retaining the ledger and signed unaccounted mass.

When the volume source leaves event order unspecified, a listed withdrawal or stated addition at either end of the mass interval records the `sample_order_default:v1` choice. The retained `sample_order_assumption` counts distinct withdrawal times and, when present, distinct addition times at those boundaries separately. Interior additions and initial charges do not depend on this choice.

## Refusals

Elemental closures propagate all [species balance refusals](reactor-balance.md) for participating species and add `non_positive_input` when total `in ≤ 0`. Gas input conflicts with a run's declared gas source return `run_fact_gas_conflict`.
