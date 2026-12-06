# Synthetic corpus simulators

Every family runs on one mechanistic reactor core (`backend/scripts/synth_data/organisms/core.py`):
explicit Euler on masses with an exact dissolved-oxygen sub-step, Monod, Haldane, Ratkowsky and Q10
kinetics helpers, oxygen uptake from an electron balance and carbon dioxide evolution from a carbon
balance, a dissolved-oxygen cascade (agitation steps, then airflow, then oxygen enrichment, driven
by a velocity-form PI controller that can unwind slower than it ramps), a ramped temperature
controller, a pulsed base pH controller, sample withdrawal, and carbon, volume and gas closures
that every truth file reports. The `clean_trajectory_carbon_audit` recomputes closure from clean trajectory columns,
including internal carbon pools, before sensor noise and assay sampling. The closure a
reading of the exported CSV gives is `balance.element_closure` ("Element closure" below).

Every truth file also carries `balance.species_ledger`. For biomass, the product and every
dissolved species the core integrates (hidden pools included) it gives the inventory
(concentration times volume) at the start and at harvest, the amounts formed and consumed
taken from the integrated rates, the amount delivered by feeds and boluses and the amount
withdrawn in samples, so that per pool formed − consumed = final − initial − delivered +
withdrawn. Each key names its unit: grams (`formed_g`), except CHO biomass, which is in
10^9 viable cells (`formed_10e9_cells`). Biomass consumed is death; product consumed is
proteolysis or hydrolysis. Yeast has no `product` entry because its product is the
`ethanol` species. `truth_metrics.Yxs_formed_*` is biomass formed per gram of carbon source
consumed (glucose; glucose and lactose for Penicillium; glycerol and methanol for Pichia),
and `Yxs_net_*` subtracts death from biomass formed. Both count what samples withdrew, which
`Yxs_observed_g_per_g` does not.

The ledger also holds the nitrogen pool of each model that exports one: `ammonia` in grams
of NH3 for CHO and Penicillium (`Ammonia (mM)`), and `nitrogen` in grams of N for yeast and
Bacillus (`Total Nitrogen (g/L)`). The family integrates these pools, not the core, and two
of them do not close as amount balances. Feed does not dilute the CHO ammonia
concentration, so its inventory gains about 4 % of the ammonia formed more than the rates
give. Yeast samples remove volume but no nitrogen, so the pool keeps the 5 % of its charge
that the samples took (seed 11 of the `PROGRAMS` recipes in `campaign_factory.py`).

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

Every parameter taken from the literature carries a `# source:` line naming the row in
[`synthetic-corpus-sources.md`](synthetic-corpus-sources.md); values no opened source supports are
marked engineering judgement in both places. Per-family tests (`backend/tests/test_synth_<family>.py`)
pin the effect sizes the designed experiments rely on, the replicate CV band (5-8 %), closure, and the
anomaly profiles (`underperforming` runs lose 25-50 % of product for a physical reason such as lower
specific productivity and earlier lysis; `process_development` runs double the parameter spread and
carry one deliberate deviation; `pathology` runs keep normal biology and add sensor faults).

## Element closure

`balance.element_closure` holds the balance of `carbon`, `nitrogen` and `electrons` over the
whole run, in moles of the element, with the NH3/H2O/CO2 reference for electrons:

- `pools.<pool>`: `start_mol`, `delivered_mol` (feeds and boluses), `withdrawn_mol` (samples)
  and `end_mol` (harvest) of each ledger pool that holds the element, weighted by its
  composition in `organisms/chemistry.py`. `carbon_dioxide.removed_mol` is the integrated CER.
  `oxygen.removed_mol` is four times the integrated OUR, so the electrons that oxygen took
  up are on the electron `out` side and `in` is what the vessel held and was fed.
- `simulated`: `in_mol` = Σ (start + delivered), `out_mol` = Σ (withdrawn + removed),
  `accumulated_mol` = Σ end, `unaccounted_mol` = in − out − accumulated, signed, and
  `closure` = (out + accumulated) / in, over every pool.
- `expected`: the same totals over the terms that a perfect reading of the exported columns
  gives. Its `closure` is the expected closure of the CSV. `element_closure.unobserved_terms`
  lists, per pool, the non-zero terms that no exported column shows.

A positive `unaccounted_mol` (closure below 1) is an amount of the element that went where no
term counts it, such as a hidden by-product. A negative one (closure above 1) came from a
source no term counts. A pool's start, end and withdrawn terms need its concentration column
(withdrawn also needs `Sampled Volume (L)`); its delivered term needs its `... Delivered (kg)`
column; carbon dioxide needs `CER (mmol/L*hr)` and oxygen `OUR (mmol/L*hr)`. Hidden pools and
dead cells have no column, so every model's expected carbon closure is below 1. Glutamine
(CHO), the nitrogen in the Bacillus glucose feed and the Penicillium ammonium feed have no
delivery column. The closure is that of the clean simulation: sensor noise, assay rounding
and pathologies are not in it. `nitrogen` is null for E. coli and Pichia, which hold no
nitrogen pool; their ammonia base is dosed by the proton balance, not by a nitrogen balance.

`gas_reference` names the reference of the gas rates: 0 °C, 1 atm and 22.4 L/mol. Airflow in
vvm is dry gas at that reference, `O2 (%)` and `CO2 (%)` are fractions of dry off-gas (the
inert balance carries no water vapour), and inlet air before oxygen enrichment is 20.95 % O2
and 0.04 % CO2. The simulator reads the generic `biomass` row in the species catalogue seed.
`biomass` records that row's formula and ash fraction, its molar mass on a total dry-mass
basis, its degree of reduction, and the dry mass of one biomass unit (0.35 g per 10^9 CHO cells).

The core derives CER and OUR from the carbon and electron balance of the rates, so the
simulated carbon and electron closures are 1 to within 1e-9 for every model. The nitrogen
residuals below were measured with ash-free biomass. They give `simulated.unaccounted_mol`
over `in_mol` for seeds 11 to 15 of the `PROGRAMS` recipes.

| Model | Nitrogen unaccounted / in | Cause |
|---|---|---|
| `cho_fed_batch` | +18 % to +24 % | The model keeps no nitrogen balance: amino acids and glutamine are consumed, and ammonia formed, at rates not tied to the nitrogen of the biomass and product formed; feed does not dilute ammonia. |
| `yeast_ethanol` | −54 % to −55 % | Growth takes 0.075 g N per g of biomass while the biomass formula holds 0.114, and samples remove no nitrogen. |
| `bacillus_secreted` | −41 % to −48 % | Lysis and proteolysis return their nitrogen to the free pool while `COMPOUNDS` keeps it in lysate and peptides; the residual is their nitrogen exactly. Neither pool is exported, so the expected closure is not affected. |
| `penicillium_penicillin` | −870 % to −900 % | Ammonium meets 8.5 % of the nitrogen demand; the rest comes from an organic nitrogen source the model does not hold. |

CHO also doses 1 M sodium carbonate as base, whose carbon (about 1 % of the carbon `in`) the
simulation does not hold, so no term counts it.
