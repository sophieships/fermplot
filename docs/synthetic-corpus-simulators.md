# Synthetic corpus simulators

Every family uses one mechanistic reactor core (`backend/scripts/synth_data/organisms/core.py`).
The core integrates masses with explicit Euler and uses an exact substep for dissolved oxygen.
It provides Monod, Haldane, Ratkowsky, and Q10 kinetics helpers. An electron balance gives
oxygen uptake, and a carbon balance gives carbon dioxide evolution. The dissolved oxygen
cascade adjusts agitation in steps, then airflow, then oxygen enrichment. A velocity-form
PI controller drives the cascade and can unwind more slowly than it ramps up.

The core ramps temperature, controls pH with base pulses, and accounts for sample withdrawal.
Every truth file reports carbon, volume, and gas closures. The `clean_trajectory_carbon_audit`
recomputes closure from clean trajectory columns, including internal carbon pools, before
sensor noise and assay sampling. The closure from reading the exported CSV is
`balance.element_closure` ("Element closure" below).

Every truth file also carries `balance.species_ledger`. It covers biomass, product,
and every dissolved species the core integrates, including hidden pools. For each pool,
it gives the start and harvest inventories as concentration times volume. It gives
the amounts formed and consumed from the integrated rates. It also records the amount
that feeds and boluses deliver and the amount that samples withdraw. For each pool,
formed − consumed = final − initial − delivered + withdrawn.

Each key names its unit. The unit is grams (`formed_g`), except for CHO biomass, which
uses 10^9 viable cells (`formed_10e9_cells`). Biomass consumption represents cell death.
Product consumption represents proteolysis or hydrolysis. Yeast has no `product` entry
because its product is the `ethanol` species.

`truth_metrics.Yxs_formed_*` is biomass formed per gram of carbon source consumed. The
carbon source is glucose, except for Penicillium (glucose and lactose) and Pichia
(glycerol and methanol). `Yxs_net_*` subtracts death from biomass formed. Both count
what samples withdrew. `Yxs_observed_g_per_g` excludes the sampled amounts.

`balance.species_ledger` also holds the nitrogen pool of each model that exports one. CHO
and Penicillium record `ammonia` in grams of NH3 (`Ammonia (mM)`). Yeast and Bacillus
record `nitrogen` in grams of N (`Total Nitrogen (g/L)`). Each family integrates its own
pool. The core does not integrate these pools. Two of the pools do not close as amount balances.

Feed does not dilute
the CHO ammonia concentration. The inventory gain exceeds the amount that the rates give
by about 4 % of the ammonia formed.

Yeast samples remove volume but no nitrogen. The pool therefore retains the 5 % of its
initial charge that the samples took (seed 11 of the `PROGRAMS` recipes in
`campaign_factory.py`).

CHO exports its simulated amino-acid assay in g/L alongside glucose, plus cumulative
glucose and amino-acid delivery records in kg. The truth sidecar records these in its
existing `assay` and `process` series groups respectively; the metric catalog identifies
them as offline assays and process variables.

The FP-510 history reference `KOM510-HIST-0003` has one source-reported productivity value at
harvest. The generator writes no yield column.

The six families share that core and differ only in their rate laws, feeds and columns:

| Family (`model_key`) | Mechanism the data shows |
|---|---|
| E. coli glucose fed-batch (`ecoli_recombinant`) | Batch glucose sized to exhaust just before feed start; exponential feed cut back at induction; acetate overflow above the respiratory ceiling with a transient post-induction respiratory dip, so only a hard induction at 37 C spills acetate past 2 g/L; soluble fraction falls with temperature (inclusion bodies); kLa ceiling per scale gives the 2,000 L vessel a lower minimum DO. |
| CHO fed-batch mAb (`cho_fed_batch`) | Lag, growth on glucose, glutamine and amino acids, lactate overflow during growth and consumption after the temperature shift, ammonia from glutamine, osmolality staircase from daily boluses and glucose shots, a lysis pool so viability is a balance, and growth-decoupled product that keeps rising after the VCD peak. |
| Pichia methanol induction (`pichia_methanol`) | Glycerol batch and fed-batch, methanol setpoint control with AOX induction lag, methanol toxicity above the 3.65 g/L inhibition threshold, product only after induction, methanol-induction sampling schedule. |
| Yeast aerobic ethanol (`yeast_ethanol`) | Crabtree overflow into ethanol from the first hours, glycerol as redox sink, ethanol tolerance per clone, diauxic ethanol oxidation after glucose depletion. |
| Bacillus secreted enzyme (`bacillus_secreted`) | Overflow split into acetate and acetoin, nitrogen-limited protease secretion with pH-dependent activity, late titer loss by proteolysis, foam proxy. |
| Penicillium penicillin (`penicillium_penicillin`) | Bajpai-Reuss style growth and penicillin kinetics, glucose repression, broth viscosity rising with biomass and falling with lysis, long-batch sampling. |

Every literature parameter carries a `# source:` line that names the row in
[`synthetic-corpus-sources.md`](synthetic-corpus-sources.md). The code and the source
document both mark values as engineering judgment if none of the consulted sources support them.
Each family's tests (`backend/tests/test_synth_<family>.py`) fix the effect sizes the
designed experiments rely on, the replicate CV band (5-8 %), closure, and the anomaly profiles.

`underperforming` runs lose 25-50 % of product for a physical reason, such as lower
specific productivity and earlier lysis. `process_development` runs double the parameter
spread and carry one deliberate deviation. `pathology` runs keep normal biology and add
sensor faults.

## Element closure

`balance.element_closure` holds the balance of `carbon`, `nitrogen` and `electrons` over the
whole run, in moles of the element, with the NH3/H2O/CO2 reference for electrons:

- `pools.<pool>`: `start_mol`, `delivered_mol` (feeds and boluses), `withdrawn_mol` (samples)
  and `end_mol` (harvest) for each `balance.species_ledger` pool that holds the element. The simulator weights
  each amount by the pool's composition in `organisms/chemistry.py`.
  `carbon_dioxide.removed_mol` is the integrated CER. `oxygen.removed_mol` is four times
  the integrated OUR. The electron `out` side includes the electrons that oxygen took up.
  The `in` side includes what the vessel held and what the feed supplied.
- `simulated`: `in_mol` = Σ (start + delivered), `out_mol` = Σ (withdrawn + removed),
  `accumulated_mol` = Σ end, `unaccounted_mol` = in − out − accumulated, signed, and
  `closure` = (out + accumulated) / in, over every pool.
- `expected`: the same totals over the terms that a perfect reading of the exported columns
  gives. Its `closure` is the expected closure of the CSV. `element_closure.unobserved_terms`
  lists, per pool, the non-zero terms that no exported column shows.

A positive `unaccounted_mol` (closure below 1) is an amount of the element that went where no
term counts it, such as a hidden by-product. A negative one (closure above 1) came from a
source no term counts. A pool's start, end, and withdrawn terms need its concentration
column. The withdrawn term also needs `Sampled Volume (L)`. The delivered term needs
its `... Delivered (kg)` column. The gas calculation needs `CER (mmol/L*hr)` for carbon
dioxide and `OUR (mmol/L*hr)` for oxygen.

Hidden pools and dead cells have no column, so every model's expected carbon closure is
below 1. Glutamine (CHO), the nitrogen in the Bacillus glucose feed, and the Penicillium
ammonium feed have no delivery column. The closure uses the clean simulation and excludes
sensor noise, assay rounding, and pathologies. `nitrogen` is null for E. coli and Pichia,
which hold no nitrogen pool. Their proton balance doses their ammonia base, so no nitrogen
balance applies to it.

`gas_reference` gives the reference for gas rates as 0 °C, 1 atm, and 22.4 L/mol. Airflow
in vvm measures dry gas at that reference. `O2 (%)` and `CO2 (%)` are fractions of dry
off-gas. The inert balance carries no water vapor. Before oxygen enrichment, inlet air
contains 20.95 % O2 and 0.04 % CO2.

The simulator reads the generic `biomass` row in the species catalog seed. `biomass`
records that row's formula, ash fraction, molar mass on a total dry-mass basis, and degree
of reduction. It also records the dry mass of one biomass unit (0.35 g per 10^9 CHO cells).

The core derives CER and OUR from the carbon and electron balance of the rates.
The simulated carbon and electron closures are 1 to within 1e-9 for every model.
The table gives nitrogen residuals from measurements with ash-free biomass. It shows
`simulated.unaccounted_mol` over `in_mol` for seeds 11 to 15 of the `PROGRAMS` recipes.

| Model | Nitrogen unaccounted / in | Cause |
|---|---|---|
| `cho_fed_batch` | +18 % to +24 % | The model keeps no nitrogen balance: amino acids and glutamine are consumed, and ammonia formed, at rates not tied to the nitrogen of the biomass and product formed; feed does not dilute ammonia. |
| `yeast_ethanol` | −54 % to −55 % | Growth takes 0.075 g N per g of biomass while the biomass formula holds 0.114, and samples remove no nitrogen. |
| `bacillus_secreted` | −41 % to −48 % | Lysis and proteolysis return their nitrogen to the free pool while `COMPOUNDS` keeps it in lysate and peptides; the residual is their nitrogen exactly. Neither pool is exported, so the expected closure is not affected. |
| `penicillium_penicillin` | −870 % to −900 % | Ammonium meets 8.5 % of the nitrogen demand; the rest comes from an organic nitrogen source the model does not hold. |

The CHO model also doses 1 M sodium carbonate as base. Its carbon represents about
1 % of the carbon `in`. The simulation does not hold that carbon, so no term counts it.
