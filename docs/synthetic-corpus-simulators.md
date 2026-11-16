# Synthetic corpus simulators

Every family runs on one mechanistic reactor core (`backend/scripts/synth_data/organisms/core.py`):
explicit Euler on masses with an exact dissolved-oxygen sub-step, Monod, Haldane, Ratkowsky and Q10
kinetics helpers, oxygen uptake from an electron balance and carbon dioxide evolution from a carbon
balance, a dissolved-oxygen cascade (agitation steps, then airflow, then oxygen enrichment, driven
by a velocity-form PI controller that can unwind slower than it ramps), a ramped temperature
controller, a pulsed base pH controller, sample withdrawal, and carbon, volume and gas closures
that every truth file reports. The `clean_trajectory_carbon_audit` recomputes closure from clean trajectory columns,
including internal carbon pools, before sensor noise and assay sampling. It does not
claim carbon closure for the observed CSV.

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
`Yxs_observed_g_per_g` does not. Ammonia (CHO, Penicillium) and assimilable nitrogen (yeast,
Bacillus) are outside the ledger: the core does not integrate them as amounts, and the CHO
and Penicillium ammonia and yeast nitrogen columns do not close as amount balances.

CHO exports its simulated amino-acid assay in g/L alongside glucose, plus cumulative
glucose and amino-acid delivery records in kg. The truth sidecar records these in its
existing `assay` and `process` series groups respectively; the metric catalog identifies
them as offline assays and process variables. CHO yield retains its product-mass over
glucose-plus-amino-acid disappearance formula, using these observed exported inputs.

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
pin the effect sizes the designed studies rely on, the replicate CV band (5-8 %), closure, and the
anomaly profiles (`underperforming` runs lose 25-50 % of product for a physical reason such as lower
specific productivity and earlier lysis; `process_development` runs double the parameter spread and
carry one deliberate deviation; `pathology` runs keep normal biology and add sensor faults).
