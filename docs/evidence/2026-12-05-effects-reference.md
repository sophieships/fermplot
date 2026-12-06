# Effects reference computations

The 40 fixtures cover 56 fits and ten fit refusals. The two-level branch contains
20 of the fixtures. Each uses constructed truth, PCG64 errors, and responses rounded
to three decimals. K and Q3 exponentiate the noisy polynomial before rounding.

The two-level fixtures use generator commit `16693c231cc0808b07488a0094499006d4e057ed`.
The surfaces branch regenerates all fixtures at `9113b2954b9177561e73ae2768f1acc03ac096c1`.
Both use NumPy 2.3.5, SciPy 1.16.3, and statsmodels 0.15.0.

## Methods and independence

The coded algebra, natural-unit SVD, and statsmodels pseudoinverse fits share the
input builder and term-selector rules. They also share output conventions and the
relative RMS floor for residuals. Statsmodels and the SVD path share the saturated
pure-error matrix and F-test formatting. Coded algebra uses grouped replicates and
partial contrasts.

The unit checker starts from fixture text. It independently orders and codes the
levels, creates grouped monomials, and fits with rank-revealing least squares.
It builds its own Type II subsets and its own pure-error and curvature matrices.
It uses NumPy and SciPy directly.

Curvature compares the equal-weight mean of distinct non-center settings with the
center response, with a block adjustment in both models. The center indicator
must raise the rank of both models. Its curvature contrast must be orthogonal
to block, main-effect, and two-factor columns within relative tolerance 1e-9.
Main-effects-relative, selected-model-relative, and run-mean values remain available
as diagnostics for estimable curvature.

The prediction paths share the block-row builder and limit decision rules. The
mean and its confidence interval use the average block. Single-run intervals
use the row for each observed block. One-sided limits use the 1 − α bound in each
direction. Range limits use the two-sided 1 − α interval. Failure takes precedence
over an unknown verdict when comparing blocks.

The region rule uses a box of fitted ranges for main-effects and two-factor fits.
Models with squares use a convex hull for each categorical combination. One
check uses signed distance to normalized facets, with explicit inequalities
for the named surface families. The other uses nonnegative least squares to
find the closest convex combination of fitted points. Each uses a tolerance
of 1e-9 coded units.

The pooled TOST uses exactly two unblocked samples. If fitted units include
center runs or blocks, the contrast uses the fitted model's residual variance
and degrees of freedom. The statsmodels path uses the same group-selection rule.

Exact optimization searches every boundary simplex face and the hull interior.
The SVD path checks it with a feasible grid, constrained refinement, and a local
tangent solve. It reconstructs the quadratic from a stencil. The two optimum paths
share the feasibility and lexicographic selection rules. Statsmodels predicts at
the exact reference optimum. Every optimum interval is pointwise at its chosen
point, and the run label uses fitted responses.

## Degrees of freedom

Triples give residual, pure-error, and lack-of-fit df. A refusal records the number
of fitted units and columns. An alias diagnostic can accompany a df refusal.

| Design | Seed | Fitted n | Models and df |
| --- | ---: | ---: | --- |
| A-corners | 47129 | 16 | categorical 9/8/1, numeric 9/8/1 |
| A1 | 47123 | 12 | main 8/3/5, two-factor 5/3/2 |
| A2 | 47123 | 12 | main 8/3/5, two-factor 5/3/2 |
| A3 | 47129 | 19 | main 15/10/5, two-factor 12/10/2 |
| B4-center | 47147 | 10 | AB 4/1/3, AB and CD refused (10/7), CD 4/1/3, main 5/1/4, two-factor refused (10/11) |
| B4 | 47147 | 8 | AB 2/0/2, AB and CD refused (8/7), CD 2/0/2, main 3/0/3, two-factor refused (8/11) |
| B5-center | 47159 | 10 | main 4/1/3, two-factor refused (10/16) |
| B5 | 47159 | 8 | main 2/0/2, two-factor refused (8/16) |
| C12-level-power | 47207 | 12 | main 5/0/5 |
| C12 | 47207 | 12 | main 5/0/5 |
| C20 | 47237 | 20 | main 10/0/10 |
| D1 | 58109 | 20 | quadratic 10/5/5 |
| D2 | 58117 | 20 | quadratic 10/5/5 |
| D3 | 58129 | 20 | quadratic 10/5/5 |
| D4 | 58321 | 19 | quadratic 9/5/4 |
| D5 | 58337 | 30 | quadratic 15/5/10 |
| D6 | 58351 | 82 | quadratic 54/5/49 |
| E | 58141 | 13 | quadratic 7/4/3 |
| E2 | 58153 | 14 | quadratic 7/4/3 |
| E3 | 58141 | 12 | quadratic 6/4/2 |
| Exact | 47351 | 8 | main 5/4/1, two-factor 4/4/0 |
| F | 58169 | 15 | quadratic 5/2/3 |
| G | 58187 | 13 | main 6/0/6, quadratic refused (13/28) |
| G2 | 58199 | 15 | main 10/2/8, quadratic refused (15/15) |
| H1 | 47261 | 9 | main 6/4/2, two-factor 5/4/1 |
| H2 | 58211 | 10 | quadratic refused (10/9), two-factor 3/0/3 |
| H2-replicated | 61351 | 12 | two-factor 5/2/3 |
| H3 | 58303 | 22 | quadratic 13/4/9 |
| I | 47123 | 11 | main 7/3/4, two-factor 4/3/1 |
| J-confounded | 47317 | 12 | main 7/3/4, two-factor 4/3/1 |
| J-three-blocks | 61339 | 18 | two-factor 12/11/1 |
| J-unequal | 47333 | 12 | main 7/2/5, two-factor 4/2/2 |
| J | 47293 | 12 | main 7/2/5, two-factor 4/2/2 |
| K | 58219 | 20 | quadratic 10/5/5 |
| Q1-center | 58231 | 10 | main 8/7/1, quadratic 7/7/0 |
| Q1 | 58231 | 8 | main 6/6/0 |
| Q2 | 58243 | 8 | main 6/6/0 |
| Q3 | 58267 | 16 | main 12/11/1 |
| Saturated | 47347 | 4 | main 1/0/1, two-factor refused (4/4) |
| Three-level | 47357 | 12 | main 8/6/2, two-factor 6/6/0 |

H1 gives saturated-corner SS 0.782001, main-effects-relative SS 0.789346, and
run-mean SS 0.589698. The saturated value agrees between its two fitted models.
J-unequal gives 0.593846, 0.699646, and 1.291312 in the same order. J-confounded and
the Q1-center quadratic each refuse curvature because the indicator adds no rank.
I previously gave curvature SS 0.972058, F 139.218421 and p 0.001309 in both fits.
The missing corner now triggers a curvature refusal in both fits. The lack-of-fit
F is 61.839230 in the main fit and 96.607988 in the two-factor fit.

J-three-blocks has curvature SS 0.476790, F 129.517774 and p 2.001826e-7.
Its average-block prediction at the center is 6.7115, with separate prediction
intervals for the three blocks. H2-replicated has curvature SS 0.107201,
F 12.369546 and p 0.072198.

Both Q1-center fits give an equivalent verdict for margins [−0.36, 0.42].
The main fit has SE 0.0497768615 and TOST p 3.468915e-5. The quadratic fit has
SE 0.0521459148 and TOST p 9.205074e-5.

## New surface checks

| Design | Optimum coordinates | Response | 95% confidence interval | 95% single-run prediction interval | Boundary |
| --- | --- | ---: | --- | --- | --- |
| D4 | (0.212017, −0.233370, 0.176760) | 3.609459 | [3.557104, 3.661813] | [3.453199, 3.765718] | No |
| D5 | (0.138211, −0.305762, 0.158603, 0.232047) | 5.838151 | [5.796344, 5.879957] | [5.699454, 5.976847] | No |
| H3 red | (−0.304754, 0.236897) | 5.262199 | [5.207217, 5.317180] | [5.121679, 5.402719] | No |
| H3 slate | (0.372775, −0.196316) | 5.851135 | [5.795845, 5.906425] | [5.710493, 5.991776] | No |

D4 loses a factorial corner. Its A² and AB columns have correlation −0.091747.
D6 fits the quadratic with 54 residual df and refuses the six-factor optimum.

At the E2 center, the early block has one-sided bounds 4.542330 and 4.801432.
The late block has bounds 5.358901 and 5.618003. The two-sided intervals are
[4.510188, 4.833573] and [5.326760, 5.650145], respectively.

| E2 limit at the center | Early | Late | Overall |
| --- | --- | --- | --- |
| Minimum 4.4 | Pass | Pass | Pass |
| Minimum 5.0 | Fail | Pass | Fail |
| Minimum 4.7 | Unknown | Pass | Unknown |
| Maximum 5.8 | Pass | Pass | Pass |
| Maximum 5.2 | Pass | Fail | Fail |
| Maximum 5.5 | Pass | Unknown | Unknown |
| Range [4.3, 5.8] | Pass | Pass | Pass |
| Range [4.95, 5.8] | Fail | Pass | Fail |
| Range [4.7, 5.8] | Unknown | Pass | Unknown |

## Agreement

These are the largest absolute differences in binary64 across the applicable
paths. C denotes coded algebra, S natural-unit SVD, M statsmodels, and I the
checker that rebuilds the design from text.

| Quantity | Paths | Largest absolute difference |
| --- | --- | --- |
| Coefficients / SE | C, S, M, I | 4.40e-13 / 6.37e-14 |
| Residual SS / residual SD | C, S, M, I | 3.35e-14 / 1.00e-14 |
| Type II SS / F / p | C, S, M, I | 5.89e-14 / 1.87e-10 / 1.28e-10 |
| Effect / SE / interval endpoint | C, S, M | 1.22e-13 / 3.07e-14 / 1.33e-13 |
| Log contrast / log SE | C, S, M | 1.37e-14 / 1.77e-16 |
| Threshold / detectable effect | C, S, M | 8.53e-14 / 1.15e-13 |
| Pure-error SS | C, S, M, I | 8.33e-17 |
| Lack-of-fit SS / F / p | C, S, M, I | 3.35e-14 / 2.42e-11 / 1.81e-13 |
| Saturated-corner curvature SS / F / p | C, S, M, I | 3.77e-15 / 8.41e-12 / 6.33e-15 |
| Main-effects-relative / selected-model-relative / run-mean curvature SS | C, S, M, I | 3.44e-15 / 2.26e-14 / 3.72e-15 |
| Alias matrix / correlations / PB unused SS | C, S, M for unused SS | 4.83e-15 / 2.22e-16 / 3.55e-15 |
| Prediction / CI endpoint / single-run endpoint | C, S, M | 3.66e-13 / 3.80e-13 / 4.01e-13 |
| Limit bound | C, S, M | 1.78e-15 |
| Canonical stationary point / eigenvalue / optimum coordinate | C, S | 1.38e-13 / 1.20e-14 / 3.60e-14 |
| Optimum response / CI endpoint / single-run endpoint | C, S, M | 2.98e-13 / 3.06e-13 / 3.27e-13 |
| Equivalence estimate / SE / interval endpoint / p | C, S, M | 2.38e-14 / 5.83e-16 / 2.49e-14 / 4.33e-15 |
| Degrees of freedom, hull flags, labels, verdicts, and refusals | All applicable paths | Exact agreement |

## Regeneration

Use the generator commit for the checked-out branch. Run from `backend/`.

```sh
uv run --locked --no-dev --group reference python -m scripts.effects_reference \
  --commit "$generator_commit" --statsmodels --out regenerated
diff -r tests/fixtures/effects_reference regenerated
```

For the plain generator, omit `--group reference` and `--statsmodels`. Run each
mode into two directories and compare them with `diff -r`. Both modes produced
byte-identical pairs on each branch.

## Reproduced published examples

The command inputs below come from the cited sections. The repository fixtures
use constructed responses throughout.

| Public section | Command | Result |
| --- | --- | --- |
| Douglas C. Montgomery, *Design and Analysis of Experiments*, 8th edition, §6.8, Example 6.7 and Table 6.24 | `Rscript --vanilla -e 'a<-scan("corners.txt"); b<-scan("centers.txt"); z<-factor(rep(seq_len(length(a)+1),c(rep(1,length(a)),length(b)))); pe<-deviance(lm(c(a,b)~z)); ss<-length(a)*length(b)/length(c(a,b))*(mean(a)-mean(b))^2; print(c(ss,pe,pf(ss/(pe/(length(b)-1)),1,length(b)-1,lower.tail=FALSE)))'` | reproduced |
| NIST/SEMATECH §5.4.7.3, full quadratic uniformity fit | `Rscript --vanilla -e 'd<-read.delim("coded.tsv"); print(summary(lm(y~a*b+I(a^2)+I(b^2),d)))'` | reproduced |
| Plackett and Burman, Table of Designs A, cyclic first rows | `make test-unit TEST_PATHS=tests/test_effects_reference.py` | reproduced |

Use the rounded coded columns for the NIST example. Use the factorial responses
from its referenced table for the Montgomery check. The center responses come
from the example text.
[NIST §5.4.7.3](https://www.itl.nist.gov/div898/handbook/pri/section4/pri473.htm),
[Plackett and Burman DOI 10.1093/biomet/33.4.305](https://doi.org/10.1093/biomet/33.4.305).

## Public methods

- NIST sections 1.3.5.18 and 5.3.3.4–5.3.3.5 give the contrast and fraction checks.
  [Yates algorithm](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35i.htm),
  [Fractional factorials](https://www.itl.nist.gov/div898/handbook/pri/section3/pri334.htm),
  [Screening designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri335.htm).
- NIST sections 5.3.3.6.1, 5.3.3.6.2, and 5.3.3.6.4 cover the surface designs and blocking.
  [Composite designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri3361.htm),
  [Box–Behnken designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri3362.htm),
  [Orthogonal blocking](https://www.itl.nist.gov/div898/handbook/pri/section3/pri3364.htm),
  [Box and Behnken DOI 10.1080/00401706.1960.10489912](https://doi.org/10.1080/00401706.1960.10489912).
- Jones and Nachtsheim give the definitive screening design properties.
  Xiao, Lin, and Bai give the folded conference construction.
  [DOI 10.1080/00224065.2011.11917841](https://doi.org/10.1080/00224065.2011.11917841),
  [DOI 10.1080/00224065.2012.11917877](https://doi.org/10.1080/00224065.2012.11917877).
- NIST sections 4.4.4.6, 4.5.1.1, and 4.5.1.2 give lack of fit and the two prediction intervals.
  Section 5.5.3.1.4 gives the stationary point and eigensystem.
  [Lack of fit](https://www.itl.nist.gov/div898/handbook/pmd/section4/pmd446.htm),
  [Mean interval](https://www.itl.nist.gov/div898/handbook/pmd/section5/pmd511.htm),
  [Single-run interval](https://www.itl.nist.gov/div898/handbook/pmd/section5/pmd512.htm),
  [Canonical analysis](https://www.itl.nist.gov/div898/handbook/pri/section5/pri5314.htm).
- Schuirmann gives the two one-sided tests and their confidence interval criterion.
  Donald J. Schuirmann, *A Comparison of the Two One-Sided Tests Procedure and the
  Power Approach for Assessing the Equivalence of Average Bioavailability*.
  [DOI 10.1007/BF01068419](https://doi.org/10.1007/BF01068419).
