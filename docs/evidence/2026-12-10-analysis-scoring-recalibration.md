# Cross-corpus analysis scoring, 2026-12-10

The tables report nearest-rank absolute relative errors as median / p95. The harness
judges a median at 10 runs and a p95 at 20 runs. The pooled rows use every eligible
run in the quantity. [Analysis scoring](../analysis-scoring.md)

## Corpora

Each run set is a 180-run `alpha_studies` campaign. The calibration seed offsets are
0, 5,260,000, 7,310,000, 9,870,000, 16,820,000, 21,430,000, 30,270,000 and 34,130,000.
The held-out offset is 41,890,000. For each offset, generate the campaign with:

    campaign = build_campaign("alpha_studies")
    runs = [run.model_copy(update={"seed": run.seed + offset}) for run in campaign.runs]
    simulate_campaign(campaign.model_copy(update={"runs": runs}), RunRecipe(seed=42), directory)

Growth, net formation and biomass yield use generator revision `v4-mechanistic-10`
(`4462df4bb`). The paired `v4-mechanistic-16` corpora (`0dcca4ee2`) supply specific-rate,
CHO qP, matched yield, and volumetric-productivity truth. The demo yield cohort comprises
117 runs from the eight studies with a declared `yield:v1` response. The scoring inputs
and estimates for legacy growth, net formation and biomass yield give the same errors
on both revisions. Use `make analysis-scoring CORPUS=DIR` for the row verdicts.

## Calibration scores

Each column is a calibration seed offset. Each score gives median / p95 relative error.

### v4-mechanistic-10

| Quantity | Model | Runs | 0 | 5,260,000 | 7,310,000 | 9,870,000 | 16,820,000 | 21,430,000 | 30,270,000 | 34,130,000 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `growth_rate_chosen_window` | `bacillus_secreted` | 15 | 1.93% / 8.33% | 4.37% / 13.19% | 4.27% / 9.34% | 4.39% / 15.41% | 2.80% / 11.04% | 1.77% / 7.71% | 3.22% / 14.69% | 3.96% / 15.84% |
| `growth_rate_chosen_window` | `cho_fed_batch` | 51 | 2.70% / 7.15% | 2.58% / 8.58% | 2.53% / 10.34% | 2.67% / 10.09% | 2.49% / 8.50% | 2.47% / 8.83% | 2.83% / 10.22% | 2.52% / 8.88% |
| `growth_rate_truth_window` | `bacillus_secreted` | 15 | 4.18% / 8.35% | 3.31% / 7.81% | 4.20% / 10.16% | 2.74% / 8.40% | 3.49% / 10.05% | 5.36% / 12.29% | 6.94% / 10.66% | 4.74% / 11.01% |
| `growth_rate_truth_window` | `cho_fed_batch` | 51 | 3.02% / 7.81% | 2.46% / 13.08% | 2.44% / 11.28% | 2.90% / 8.99% | 2.49% / 8.43% | 2.63% / 7.30% | 2.88% / 9.22% | 2.02% / 7.30% |
| `growth_rate_truth_window` | `yeast_ethanol` | 29 | 2.63% / 20.82% | 3.69% / 13.58% | 3.46% / 13.83% | 3.63% / 16.70% | 4.30% / 11.47% | 4.09% / 13.15% | 4.78% / 10.99% | 3.96% / 11.36% |
| `growth_rate_on_amounts` | `bacillus_secreted` | 15 | 4.44% / 8.63% | 3.57% / 7.58% | 4.22% / 10.40% | 2.88% / 8.62% | 3.64% / 10.25% | 5.22% / 12.52% | 7.12% / 10.94% | 4.78% / 11.20% |
| `growth_rate_on_amounts` | `yeast_ethanol` | 29 | 2.63% / 20.75% | 3.66% / 13.13% | 3.42% / 13.76% | 3.64% / 16.69% | 4.27% / 11.14% | 4.05% / 13.09% | 4.48% / 10.97% | 3.97% / 11.25% |
| `net_formation` | `bacillus_secreted` | 15 | 3.05% / 13.09% | 1.87% / 8.57% | 4.21% / 12.80% | 2.69% / 8.56% | 2.67% / 6.89% | 5.91% / 17.70% | 2.05% / 6.01% | 2.61% / 12.74% |
| `biomass_yield_on_glucose` | `bacillus_secreted` | 15 | 3.18% / 12.54% | 1.89% / 9.36% | 3.78% / 12.46% | 2.63% / 9.24% | 2.37% / 6.66% | 5.51% / 18.39% | 2.16% / 6.43% | 2.29% / 11.22% |
| `biomass_yield_on_glucose` | `yeast_ethanol` | 29 | 4.12% / 8.33% | 3.57% / 9.30% | 4.52% / 8.37% | 2.42% / 7.98% | 3.16% / 6.77% | 3.45% / 6.68% | 4.79% / 12.75% | 3.37% / 9.19% |

### v4-mechanistic-16

| Quantity | Model | Runs | 0 | 5,260,000 | 7,310,000 | 9,870,000 | 16,820,000 | 21,430,000 | 30,270,000 | 34,130,000 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `mean_specific_rate` | ALL | 129 | 1.80% / 9.87% | 1.93% / 6.98% | 1.83% / 10.70% | 1.73% / 8.56% | 1.65% / 7.51% | 2.00% / 10.01% | 1.80% / 9.34% | 1.80% / 8.96% |
| `cho_qp` | `cho_fed_batch` | 51 | 3.47% / 10.55% | 4.53% / 11.29% | 4.58% / 11.27% | 6.03% / 12.51% | 5.27% / 12.89% | 4.04% / 12.49% | 4.56% / 11.19% | 5.73% / 14.96% |
| `cho_qp` | ALL | 51 | 3.47% / 10.55% | 4.53% / 11.29% | 4.58% / 11.27% | 6.03% / 12.51% | 5.27% / 12.89% | 4.04% / 12.49% | 4.56% / 11.19% | 5.73% / 14.96% |
| `volumetric_productivity` | `cho_fed_batch` | 51 | 3.64% / 9.44% | 3.34% / 8.95% | 3.54% / 11.20% | 5.28% / 11.98% | 4.57% / 14.18% | 3.73% / 11.51% | 4.36% / 11.52% | 4.81% / 13.43% |
| `volumetric_productivity` | `pichia_methanol` | 20 | 3.44% / 9.40% | 4.00% / 11.11% | 3.31% / 11.59% | 2.44% / 11.97% | 3.06% / 10.23% | 3.40% / 8.78% | 5.63% / 10.11% | 4.59% / 10.55% |
| `volumetric_productivity_culture_average` | `cho_fed_batch` | 51 | 3.69% / 9.33% | 3.36% / 8.80% | 3.56% / 11.22% | 5.27% / 11.99% | 4.53% / 14.09% | 3.68% / 11.54% | 4.37% / 11.33% | 4.83% / 13.40% |
| `volumetric_productivity_culture_average` | `pichia_methanol` | 20 | 3.26% / 9.09% | 3.65% / 10.52% | 3.27% / 10.94% | 2.44% / 11.53% | 2.98% / 9.84% | 3.38% / 8.47% | 5.60% / 10.03% | 4.37% / 10.48% |
| `demo_product_yield` | `ecoli_recombinant` | 36 | 5.29% / 16.87% | 4.47% / 12.28% | 4.80% / 17.38% | 4.03% / 11.66% | 4.29% / 11.99% | 3.39% / 11.33% | 5.81% / 14.61% | 4.47% / 11.42% |
| `demo_product_yield` | `pichia_methanol` | 12 | 3.27% / 9.01% | 3.79% / 16.68% | 3.56% / 13.24% | 3.23% / 13.48% | 5.37% / 11.65% | 3.52% / 8.21% | 4.77% / 11.83% | 2.71% / 10.77% |
| `demo_product_yield` | ALL | 117 | 3.96% / 13.34% | 3.96% / 12.28% | 4.41% / 13.49% | 3.46% / 11.48% | 4.10% / 12.93% | 3.72% / 11.33% | 4.83% / 12.25% | 4.83% / 11.42% |

## Limits and held-out check

Recalibrated limits use the largest value of each statistic across the eight calibration
corpora, increased by 25% and rounded up to a half percentage point. The maxima are
shown at the precision used for calibration. The verdict uses
the 41,890,000 corpus. The Penicillium chosen-window and CHO demo yield rows use their
original limits because of the reproduced cases in #866 and #867. The CHO chosen-window
row met its original limits in all eight calibration corpora. The matched ethanol-yield errors
meet their limits throughout. CHO breaches both the chosen-window p95 limit and the
demo yield limits on the holdout. The full scoring command passes 96 of 98 judged rows.

| Quantity | Model | Old limit | Calibration maxima | New limit | Holdout errors | Holdout |
| --- | --- | --- | --- | --- | --- | --- |
| `growth_rate_chosen_window` | `bacillus_secreted` | 5.00% / 12.00% | 4.390475366964935% / 15.83651995789753% | 5.50% / 20.00% | 5.08% / 11.45% | Pass |
| `growth_rate_chosen_window` | `cho_fed_batch` | 4.00% / 12.00% | 2.8313521159898453% / 10.344629892163297% | 4.00% / 12.00% | 2.95% / 14.08% | Fail |
| `growth_rate_chosen_window` | `penicillium_penicillin` | 4.00% / 12.00% | 4.081388405078211% / 10.252478618025668% | 4.00% / 12.00% | 1.37% / 7.03% | Pass |
| `growth_rate_truth_window` | `bacillus_secreted` | 5.00% / 12.00% | 6.935842238473085% / 12.292865091993262% | 9.00% / 15.50% | 4.57% / 11.56% | Pass |
| `growth_rate_truth_window` | `cho_fed_batch` | 4.00% / 12.00% | 3.0234171300562544% / 13.075632235282336% | 4.00% / 16.50% | 2.53% / 9.36% | Pass |
| `growth_rate_truth_window` | `yeast_ethanol` | 4.00% / 22.00% | 4.7810428974433654% / 20.818691764314748% | 6.00% / 26.50% | 4.79% / 11.33% | Pass |
| `growth_rate_on_amounts` | `bacillus_secreted` | 5.00% / 12.00% | 7.11799891450711% / 12.520812174540136% | 9.00% / 16.00% | 4.79% / 11.83% | Pass |
| `growth_rate_on_amounts` | `yeast_ethanol` | 4.00% / 22.00% | 4.476566974600918% / 20.752392455311003% | 6.00% / 26.00% | 4.78% / 11.32% | Pass |
| `net_formation` | `bacillus_secreted` | 5.00% / 12.00% | 5.906361164102684% / 17.702037038432178% | 7.50% / 22.50% | 2.56% / 7.21% | Pass |
| `biomass_yield_on_glucose` | `bacillus_secreted` | 5.00% / 12.00% | 5.514525578204801% / 18.394388702224784% | 7.00% / 23.00% | 2.43% / 6.19% | Pass |
| `biomass_yield_on_glucose` | `yeast_ethanol` | 5.00% / 12.00% | 4.7876015647026544% / 12.745979006042096% | 6.00% / 16.00% | 3.23% / 11.17% | Pass |
| `mean_specific_rate` | ALL | 2.50% / 13.50% | 1.998745347709318% / 10.700949864012399% | 2.50% / 13.50% | 1.70% / 8.96% | Pass |
| `cho_qp` | `cho_fed_batch` | 4.50% / 13.50% | 6.032797786466613% / 14.96242164193327% | 8.00% / 19.00% | 5.06% / 14.39% | Pass |
| `cho_qp` | ALL | 4.50% / 13.50% | 6.032797786466613% / 14.96242164193327% | 8.00% / 19.00% | 5.06% / 14.39% | Pass |
| `volumetric_productivity` | `cho_fed_batch` | 5.00% / 14.00% | 5.277867092119481% / 14.184217203755417% | 7.00% / 18.00% | 5.05% / 15.12% | Pass |
| `volumetric_productivity` | `pichia_methanol` | 4.50% / 14.50% | 5.626513099800162% / 11.974848726286083% | 7.50% / 15.00% | 3.84% / 13.98% | Pass |
| `volumetric_productivity_culture_average` | `cho_fed_batch` | 5.00% / 14.50% | 5.271772659012557% / 14.089533946330027% | 7.00% / 18.00% | 5.02% / 15.14% | Pass |
| `volumetric_productivity_culture_average` | `pichia_methanol` | 4.50% / 14.00% | 5.60076510288516% / 11.52606861545032% | 7.50% / 14.50% | 3.13% / 13.43% | Pass |
| `ethanol_yield_on_glucose` | `yeast_ethanol` | 5.00% / 12.00% | 4.076137439176035% / 9.782215265572514% | 5.00% / 12.00% | 2.44% / 8.10% | Pass |
| `ethanol_yield_on_glucose` | ALL | 5.00% / 12.00% | 4.076137439176035% / 9.782215265572514% | 5.00% / 12.00% | 2.44% / 8.10% | Pass |
| `demo_product_yield` | `cho_fed_batch` | 5.00% / 12.00% | 6.194660985311912% / 17.35780021433191% | 5.00% / 12.00% | 5.44% / 14.05% | Fail |
| `demo_product_yield` | `ecoli_recombinant` | 5.00% / 12.00% | 5.810304359294359% / 17.37647234698509% | 7.50% / 22.00% | 4.68% / 12.76% | Pass |
| `demo_product_yield` | `pichia_methanol` | 5.00% / 12.00% | 5.366561280566809% / 16.680427003371237% | 7.00% / 21.00% | 3.26% / 14.85% | Pass |
| `demo_product_yield` | ALL | 5.00% / 12.00% | 4.829074071980945% / 13.490372063705822% | 6.50% / 17.00% | 4.60% / 12.76% | Pass |


## Runs that set the calibration maxima

Each cell gives the seed offset, run seed, and relative error with observed → clean
assays. The assay times and recorded process readings stay fixed. For chosen-window
growth the selector runs on the clean biomass. For specified-window growth the time
bounds stay fixed. Values shown as 0.00% are below the table's precision.

| Quantity | Model | Median witness | p95 witness |
| --- | --- | --- | --- |
| `growth_rate_chosen_window` | `bacillus_secreted` | 9,870,000, `10470038`: 4.39% → 1.91% | 34,130,000, `34730035`: 15.84% → 1.76% |
| `growth_rate_chosen_window` | `cho_fed_batch` | 30,270,000, `30870015`: 2.83% → 2.72% | 7,310,000, `7817003`: 10.34% → 4.01% |
| `growth_rate_truth_window` | `bacillus_secreted` | 30,270,000, `30870038`: 6.94% → 0.72% | 21,430,000, `22030038`: 12.29% → 0.87% |
| `growth_rate_truth_window` | `cho_fed_batch` | 0, `502008`: 3.02% → 1.47% | 5,260,000, `5762010`: 13.08% → 4.20% |
| `growth_rate_truth_window` | `yeast_ethanol` | 30,270,000, `30870029`: 4.78% → 0.96% | 0, `504010`: 20.82% → 2.12% |
| `growth_rate_on_amounts` | `bacillus_secreted` | 30,270,000, `30870038`: 7.12% → 0.49% | 21,430,000, `22030038`: 12.52% → 0.56% |
| `growth_rate_on_amounts` | `yeast_ethanol` | 30,270,000, `30774012`: 4.48% → 0.71% | 0, `504010`: 20.75% → 2.10% |
| `net_formation` | `bacillus_secreted` | 21,430,000, `22030040`: 5.91% → 0.11% | 21,430,000, `21935003`: 17.70% → 0.01% |
| `biomass_yield_on_glucose` | `bacillus_secreted` | 21,430,000, `22030039`: 5.51% → 0.05% | 21,430,000, `21935003`: 18.39% → 0.02% |
| `biomass_yield_on_glucose` | `yeast_ethanol` | 30,270,000, `30774017`: 4.79% → 0.04% | 30,270,000, `30774007`: 12.75% → 0.05% |
| `mean_specific_rate` | ALL | 21,430,000, `21934005`: 2.00% → 0.18% | 7,310,000, `7814003`: 10.70% → 0.29% |
| `cho_qp` | `cho_fed_batch` and ALL | 9,870,000, `10470045`: 6.03% → 1.29% | 34,130,000, `34730047`: 14.96% → 0.99% |
| `volumetric_productivity` | `cho_fed_batch` | 9,870,000, `10377021`: 5.28% → 0.00% | 16,820,000, `17420015`: 14.18% → 0.00% |
| `volumetric_productivity` | `pichia_methanol` | 30,270,000, `30773012`: 5.63% → 0.00% | 9,870,000, `10373008`: 11.97% → 0.00% |
| `volumetric_productivity_culture_average` | `cho_fed_batch` | 9,870,000, `10377021`: 5.27% → 0.00% | 16,820,000, `17420015`: 14.09% → 0.05% |
| `volumetric_productivity_culture_average` | `pichia_methanol` | 30,270,000, `30773012`: 5.60% → 0.44% | 9,870,000, `10373008`: 11.53% → 0.42% |
| `demo_product_yield` | `ecoli_recombinant` | 30,270,000, `30771022`: 5.81% → 0.07% | 7,310,000, `7816004`: 17.38% → 0.06% |
| `demo_product_yield` | `pichia_methanol` | 16,820,000, `17323010`: 5.37% → 0.11% | 5,260,000, `5763004`: 16.68% → 0.00% |
| `demo_product_yield` | ALL | 34,130,000, `34637007`: 4.83% → 0.45% | 7,310,000, `7816006`: 13.49% → 0.06% |

## Ethanol error by reference

Each alpha row has 29 yeast runs. The preview has two. Each pair is the median / p95
relative error of the same estimate against the indicated reference.

| Seed offset | Signature | Shared-assay balance |
| --- | --- | --- |
| 0 | 2.86% / 10.43% | 2.40% / 9.78% |
| 5,260,000 | 3.22% / 6.65% | 2.95% / 7.20% |
| 7,310,000 | 4.06% / 7.92% | 3.58% / 6.97% |
| 9,870,000 | 2.63% / 10.28% | 2.61% / 7.58% |
| 16,820,000 | 3.23% / 8.28% | 3.26% / 6.56% |
| 21,430,000 | 2.99% / 9.53% | 2.21% / 7.30% |
| 30,270,000 | 3.15% / 8.75% | 3.41% / 8.70% |
| 34,130,000 | 4.13% / 8.12% | 4.08% / 8.43% |
| 41,890,000 (held out) | 4.20% / 9.05% | 2.44% / 8.10% |
| Committed preview | 0.23% / 3.09% | 3.57% / 4.71% |


## Ethanol reference

Run `300008` in the committed preview gives 0.416940 g/g. Its signature is 0.416000 g/g,
giving 0.23% error. Its shared-assay material balance is 0.398182 g/g, giving 4.71% error.
The shared-assay balance spans 0 to 60 hours and credits analytical withdrawals. It is
the reference for `ethanol_yield_on_glucose`.

## Demo product yield

The unshifted demo cohort gives 3.96% / 13.34% pooled and 5.29% / 16.87% for
recombinant E. coli. Seven of 117 runs exceed 12% error. Substituting only the clean
product concentrations at the opening and closing assays reduces the seven errors to
0.13–0.31%. The substitution uses the recorded volume, substrate and withdrawals.

## CHO yield across a feed bolus (#867)

Run `30777004` sets the CHO demo yield median at offset 30,270,000. The shared assay
window is 72.55–312 h, and the first bolus starts at 72.512 h. The clean glucose-delivery
counter reads 0 kg at 72.50 h and 2.450352 kg at both 72.55 and 72.75 h. Linear interpolation
from the 15-minute readings gives 0.490070 kg at 72.55 h. It places about 1.96 kg of
glucose in the balance after the opening assay.

The reported yield is 0.160516 g/g against 0.169560 g/g, a 5.33% error. Clean values on
the same clocks still give 4.16% error. Adding the recorded post-bolus counter value
at 72.55 h reduces the error to 0.34% with the observed assays. Adding clean delivery,
volume and sample counter readings at that time to the clean case gives 0.000001%
error over the same window.

## Held-out CHO growth suggestion

The held-out CHO chosen-window p95 run is `42490042`. Its rate error is 14.08%, with
23.45–95.75 h selected. With clean viable cell density the selected interval is the same
and the error is 4.69%. The dense reference fits 24–120 h. All eight calibration corpora
meet the 12.00% p95 limit.

## Company-history mean specific rate

The 129-run alpha pool peaks at 1.99875% median and 10.70095% p95. The rule gives
2.50% / 13.50%. The committed preview has two scored runs per model and a 2.59%
pooled median. Its 5.99% p95 is descriptive because only ten runs enter the row.

For the preview calibration, each of its five models carries one fifth of the weight
within each alpha corpus. Every eligible run of a model shares that model's weight.
The weighted median is the smallest error with at least half the weight at or below it.

| Seed offset | Median weighted to the preview |
| --- | ---: |
| 0 | 2.74% |
| 5,260,000 | 2.23% |
| 7,310,000 | 3.28% |
| 9,870,000 | 2.44% |
| 16,820,000 | 2.21% |
| 21,430,000 | 2.83% |
| 30,270,000 | 2.44% |
| 34,130,000 | 2.60% |
| 41,890,000 (held out) | 2.56% |

The largest weighted calibration median is 3.281842230938908%. Adding 25% and rounding
up gives 4.50%. Both company-history campaigns use that median limit, selected by
the manifest campaign. The committed preview passes all 18 judged rows.

The preview median run `300012` changes from 2.59% to 0.10% error with clean biomass.
The preview p95 run `300005` changes from 5.99% to 0.007% error.

## Penicillium growth window (#866)

At offset 9,870,000, the chosen-window median and p95 are 4.08% and 8.99%. For the
median run `10378061`, replacing dry-cell-weight readings with clean concentrations
moves the selected window from 0–31.35 h to 7.8–37.5 h and lowers the error to 0.14%.

For p95 run `10470056`, the five-point search selects 0–31.8 h with both observed and
clean dry-cell-weight readings. The clean slope is 0.079329 h⁻¹ against the generator's
0.083900 h⁻¹, a 5.45% error. The reference window spans 3–36 h and contains four assays
at 9.15, 16.95, 23.65 and 31.8 h. Their clean concentrations are 1.063699, 2.095633,
3.670413 and 7.113954 g/L. A log-linear fit to those four points gives 0.083864 h⁻¹
and 0.043% error. The five-point minimum forces the suggested window to include
inoculation and lag in this run.

The largest calibration p95 is 10.25% on run `5860051` at offset 5,260,000. Its
reference window has four assays between 3 and 34 h. With clean data the suggestion
still starts at 0 h and ends at 33.05 h, giving 6.04% error.

## Specific rates with zero biomass (#865)

At offset 9,870,000 both specific-rate methods return `non_positive_amount` on 13 of
15 Bacillus runs over the whole run. Both return values for all 15 using the fed interval.
In run `10375001`, the exported dry cell weight at 0 and 0.95 hours is 0.00 g/L. The
clean initial value is 0.028181 g/L and the assay's detection limit is 0.1 g/L. The
recorded feed start is 11.807 hours. The two zeros in this run represent readings below
the detection limit.

A true zero also produces `non_positive_amount` over the whole interval. Reproduce with
both product and biomass at 0, 2 and 4 g/L at hours 0, 1 and 2. Supply constant 2 L volume
every half hour with zero delivery and withdrawals. The cumulative product formation is
0, 4 and 8 g. The cumulative biomass exposure is 0, 2 and 8 g·h. The mean is 1 g/(g·h),
and the fitted slope with an intercept is 12/13 g/(g·h). The zero point contributes a
finite trapezoid to the integral.
