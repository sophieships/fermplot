# Experiment effects calibration on regenerated pilot campaigns, 2026-11-16

How often the experiment effects model (`contracts/study-effects.md`) covers a known truth with
its 95% interval, and how often it calls a term or effect resolved when the truth is no
effect, on 400 regenerated campaigns of the alpha pilot experiment's design.

Measured at `3c773919e` (branch `test/2107-effects-calibration`: main at `7597a81e0` plus
the instrument) on Sophie's laptop (macOS), in process, with no database, started
12:15 UTC, one process, about 4 h 10 min. `STUDY_MODEL_VERSION` 1, `EVALUATOR_VERSION` 2,
generator revision `v4-mechanistic-6`. The rounding rule of #2183 merged afterwards.
Refitting all 400 campaigns with it from the unit values kept in the checkpoint changes no
call: 13 estimates of 10⁻¹⁵ or smaller become zero and no other number moves by more than
one part in 10⁹.

## Method

From `backend/`:

    uv run python -m scripts.study_calibration --campaigns 200 --truth-replicates 200 --out <dir>/result.json

The design is the pilot's: 28 units in two blocks of 14, induction temperature (25, 30,
37 °C) by IPTG (0.1, 0.5, 1 mM), the four corners and the centre duplicated in each block,
18 residual degrees of freedom. Each campaign simulates every unit with a fresh seed
(base seed 2,107,000,000; the seed rule is in the result file), evaluates final titer and
maximum acetate with the product's evaluator, and fits the model on the raw and the log
scale. Two variants, 200 campaigns each:

- **planted**: the pilot as defined. Block 2 uses medium lot `M1-L2`, and unit U28
  (37 °C, 1 mM, block 2) is the generator's underperforming unit.
- **null**: block 2 uses the default medium and U28 is a normal unit, so the block has no
  true effect. It is fitted as the pilot, and again with an "Unused factor" (levels A and
  B, balanced within blocks, no influence on the simulation), which adds three terms and
  one effect whose truth is no effect.

Truth is the mean of 200 replicate simulations of each of the 19 unit types, combined
three ways: the model's estimator applied to the expected unit values (**expected
estimate**), the equal-weight average over the grid, and the same over normal units only.
Coverage below is against the expected estimate. No fit refused and no unit was left out.

A rate of 95% or of 5% counted over 200 campaigns has a standard error of about 1.5
points.

## Null variant

Campaigns of 200 whose 95% interval covers the truth, fitted as the pilot:

| Effect | Acetate, log | Acetate, raw | Titer, log | Titer, raw |
|---|---|---|---|---|
| Block 2 vs 1 (truth 0) | 193 | 197 | 195 | 195 |
| Temperature 30 vs 25 | 193 | 196 | 191 | 188 |
| Temperature 37 vs 25 | 191 | 188 | 193 | 192 |
| IPTG 0.5 vs 0.1 | 194 | 198 | 195 | 196 |
| IPTG 1 vs 0.1 | 193 | 192 | 194 | 191 |

Pooled 3,865 of 4,000 (96.6%); lowest 188 (94.0%), highest 198 (99.0%).

Campaigns of 200 in which a term whose truth is no effect is called resolved:

| Term | Acetate, log | Acetate, raw | Titer, log | Titer, raw |
|---|---|---|---|---|
| Block, fitted as the pilot | 7 | 3 | 5 | 5 |
| Block, with the unused factor | 8 | 5 | 6 | 8 |
| Unused factor | 9 | 6 | 7 | 9 |
| Temperature × unused factor | 10 | 5 | 4 | 9 |
| IPTG × unused factor | 8 | 8 | 14 | 12 |

Pooled over the four terms of the wider model 128 of 3,200 (4.0%), against a nominal 5%;
the block fitted as the pilot 20 of 800 (2.5%). The unused factor's effect (B vs A) is
covered in 192, 197, 195 and 189 campaigns of 200.

## Planted variant

Campaigns of 200 whose 95% interval covers the expected estimate:

| Effect | Acetate, log | Acetate, raw | Titer, log | Titer, raw |
|---|---|---|---|---|
| Block 2 vs 1 | 196 | 195 | 199 | 198 |
| Temperature 30 vs 25 | 197 | 198 | 200 | 198 |
| Temperature 37 vs 25 | 198 | 198 | 200 | 199 |
| IPTG 0.5 vs 0.1 | 197 | 200 | 200 | 200 |
| IPTG 1 vs 0.1 | 199 | 199 | 200 | 197 |

Pooled 3,968 of 4,000 (99.2%): the intervals are wider than 95% needs. U28 sits far from
the other unit of its cell and the model has no term for it, so it enters the residual
standard deviation. The block effect's mean half-width is 0.118 on log titer against
0.069 in the null variant, 0.198 against 0.153 on raw titer, 0.072 against 0.056 on log
acetate and 0.109 against 0.084 on raw acetate.

The same unit moves the block estimate. On log titer the expected estimate of block 2
against block 1 is −0.093, and −0.049 over normal units only, which is the medium lot;
on raw titer −0.167 against −0.105 g/L. The block term is called resolved in 33 of 200
campaigns on log titer and 51 on raw titer, 189 on log acetate and 93 on raw acetate.

Refitting each campaign from the unit values kept in the checkpoint, the unit with the
largest absolute standardised residual is U28 in 200 of 200 campaigns on log titer and
192 on raw titer, where the largest residual exceeds 3 in 182 and 96 campaigns, and in 87
and 97 on log and raw acetate. In the null variant no unit is named in more than 20
campaigns on titer.

## Smallest resolvable effect

Among the fits in which the true effect is at least the fit's own smallest resolvable
effect, the share that call the effect resolved. Rows in which every such fit resolves,
or all but one, are left out:

| Variant, model | Effect | Scale | Resolved |
|---|---|---|---|
| null, pilot | Titer, temperature 37 vs 25 | log | 145 of 155 |
| null, pilot | Titer, temperature 37 vs 25 | raw | 142 of 154 |
| null, unused factor | Titer, temperature 37 vs 25 | log | 126 of 141 |
| null, unused factor | Titer, temperature 37 vs 25 | raw | 135 of 145 |
| planted | Acetate, block 2 vs 1 | log | 160 of 164 |
| planted | Titer, temperature 30 vs 25 | log | 119 of 121 |
| planted | Titer, temperature 37 vs 25 | log | 39 of 44 |
| planted | Titer, temperature 37 vs 25 | raw | 118 of 124 |

Every share is above the 0.80 the figure is defined by. The condition selects fits with a
small residual standard deviation, which are also the ones that resolve, so the shares
overstate the power at a fixed effect size.

## Limits

- One design, 28 units and 18 residual degrees of freedom. Nothing here measures a small
  or badly unbalanced experiment.
- The generator draws each unit's error independently and gives the block a fixed
  effect, which is the model's own assumption. Day-to-day variation shared within a
  block is not simulated.
- The tallies are not independent: the two scales, the two responses and the two null
  models are fitted to the same 200 campaigns.
- On raw acetate the units at 37 °C and 1 mM, where acetate is highest, vary more than
  the rest: in the null variant the largest standardised residual exceeds 3 in 67 of 200
  campaigns on raw acetate against 13 on raw titer, and three of that cell's four units
  are the ones named most often. The model assumes one variance.
- 200 campaigns separate 95% from 90% or 99%, and do not separate 95% from 96.6%.
