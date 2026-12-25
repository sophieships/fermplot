# Numerical verification index

**For a checkout with PR #1008, compare the combined candidate. For the original application, use the standalone candidate.** Both contain the same support correction. Applying both would duplicate it. These are review branches. Keep existing assignments, patches, holds and review decisions intact.

The [measurements and reproduction record](../../../docs/evidence/2026-12-25-effects-verification.md) distinguishes the results on two platforms. The [checker guide](../README.md) states exactly what Lean proves. To reproduce the key result without installing Lean, use [challenge.py](challenge.py) with the backend environment.

## Git revisions

Use revision `2837f1d9ca714b1f879e0e366c5d89dc1abc00c9` for reference results. Record the actual parent and head when testing a different revision.

| Contents | Git branch | Exact commit |
| --- | --- | --- |
| Baseline and all 112 Lean sources | research/20261224-verified-checker | `7eedcf87376731f4c8a87a5919588547817ab7cc` |
| Standalone support correction, independent model 39 and split-plot 37 | research/20261224-support-candidate | `f3d29667fba3f95466aa705c727fcd30e121771e` |
| Equivalence change alone, independent model 39 and split-plot 38 | PR #1008 at measurement | `5e7fc1edd72413480ec8db0629362278fc2004d2` |
| Support after the equivalence change, independent model 40 and split-plot 38 | research/20261225-support-after-1008 | `c14e564dbdcd646721424c745ba1f1ab36ab5767` |

The combined commit has the measured PR head as its only parent. The independent changes conflict in model.py, the independent read fixture and the study-effects contract. Check the current parent before applying an incremental diff. Additional residual or split-plot changes need a fresh version and digest review. Do not commit a digest produced by a different set of rules.

## Compare the two boxes

Use separate clean copies. The following commands leave the current branch and any open work untouched. The project copy containing this file supplies the checker. Its application tree is the reference version. Set APP to the root of the candidate checkout.

```sh
# Start at the root of the checkout containing this index.
KIT="$PWD/spikes/lean-checker"
export OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
make -C "$APP" backend-env
PYTHONPATH="$PWD/backend:$KIT" "$APP/backend/.venv/bin/python" -B "$KIT/cloud/challenge.py"
PYTHONPATH="$APP/backend:$KIT" "$APP/backend/.venv/bin/python" -B "$KIT/cloud/challenge.py" --candidate
```

The first call records the actual baseline. Platform differences are expected. The second requires both disputed rows to be outside support, both direct interval checks to fail and an interior box to pass. When the covariance bound is unavailable, the public result must be unresolved for that reason. The script records this separately from the named prediction and the direct box test.

## Exact decimal contact in case 62

[The contact check](contact.py) reproduces the disputed center using a one-factor quadratic on 1000000, 1000000.000001 and two observations at 1000001. Run it with the same KIT, APP and thread settings as the box comparison.

```sh
PYTHONPATH="$APP/backend:$KIT" "$APP/backend/.venv/bin/python" -B "$KIT/cloud/contact.py"
```

| Input in planned units | Relative excess for the exact physical design |
| --- | ---: |
| `1000000.0000010000000005` | −9.9950100 × 10⁻¹⁶ |
| `1000000.00000100000000050000049` | −1.9501981 × 10⁻¹⁷ |
| `1000000.00000100000000050000050` | +4.9799950 × 10⁻¹⁹ |

The last input comes from 70 bisections followed by serialization to 30 significant digits. That serialization crosses the physical threshold. Shortening the text to the first input changes the answer. The physical reference interpolates the three independent level means with rational Lagrange weights.

All three inputs map to the same binary64 code even when rounded only once. Exact arithmetic on the stored model rows gives a relative excess of approximately −7.9827810 × 10⁻¹³ for all three. A comparison based only on those rows cannot distinguish the physical inputs.

On the combined revision, Linux and macOS agreed on three settings at nine widths each. For every setting, the center and zero-width check passed. All eight positive-width checks reported violations. Keep physical and stored-row findings separate when evaluating support policy.

## A false detection with eight observations in case 43

[The contrast check](factor_contrast.py) uses two differences to eliminate the slope of B in an additive fit. Use the backend environment of either the baseline or combined candidate.

```sh
PYTHONPATH="$APP/backend" "$APP/backend/.venv/bin/python" -B "$KIT/cloud/factor_contrast.py"
```

Repeat each row for C equal to −1 and +1. Set all four factors to numeric. Use the model selected by the application.

| A | B | D | Reading |
| ---: | ---: | ---: | ---: |
| 0.7 | 0.70 | −1 | 0 |
| 0.7 | 0.71 | +1 | 1 |
| 0.9 | 0.92 | −1 | 2 |
| 0.9 | 0.90 | +1 | 0 |

At fixed A and C, changing D gives two reading differences, 1 and −2. Let u and v denote the corresponding changes in B. The D contrast is (v + 2u) / (v − u). The entered decimals give u = 0.01 and v = −0.02, so the contrast is zero. The stored B codes give exactly −1/2456508887656634.

For the reference and combined revisions on Linux x86-64 and macOS arm64, the term and contrast both report detection, with a term p-value of zero. The estimate is about −4.07 × 10⁻¹⁶. The readings are exact integers. The result follows from the stored level codes, even with exact arithmetic on those codes.

With B set to 0, 0.125, 1 and 0.75 in row order, the changes still cancel but the codes are exactly representable. Both revisions give a zero contrast and a term p-value of one. On each design, adding either +2⁻²⁴ or −2⁻²⁴ to the D = +1 readings preserves the corresponding genuine detection. These six checks isolate the mechanism in this example. They do not establish how often it occurs.

## A distinct decimal that shares a fitted code in case 63

The last two records from [contact.py](contact.py) use levels 20, 20.00000000573765, 21 and 21. The second level and a different input, `20.000000005737650049`, both map to `-0x1.ffffff9d6d8c6p-1`. The typed query exceeds the physical leverage limit by a relative 1.60801635 × 10⁻⁸. The stored query equals the fitted row. Its relative excess is −9.99999999 × 10⁻¹⁰. Both platforms label the stored row tested.

With the combined candidate, the macOS arm64 run passed the zero-width check and found a violation for the different input at half-width 10⁻¹⁸. The local Linux x86-64 run withheld both as `covariance_unresolved`. Record the covariance check on every run. An exact comparison after coding cannot recover the original decimal distinction.

## Compare threshold decisions and call costs

Use [replay_thresholds.py](replay_thresholds.py) with the support candidate on top of the equivalence change. It checks point support and the optimum boundary predicate on both sides of their different thresholds. It uses the exact corner maximum for the two-factor linear test boxes. The procedure checks the predicate used in optimum searches without running the optimizer. A direct interval check that declines an inside box is counted separately from a false pass.

```sh
PYTHONPATH="$APP/backend:$KIT" "$APP/backend/.venv/bin/python" -B "$KIT/cloud/replay_thresholds.py"
PYTHONPATH="$APP/backend:$KIT" "$APP/backend/.venv/bin/python" -B "$KIT/cloud/measure_support.py"
```

On the combined revision, the two local platforms each checked 56 fits, 5,580 point queries and 3,348 boxes. All support and boundary decisions matched the rational reference. The direct interval test accepted 630 boxes, none outside. It withheld another 873 whose exact corner values were within the limit. Subdivision and the public equipment verdict are separate steps.

[measure_support.py](measure_support.py) uses three full quadratic sizes with nominal and measured levels. It reports the median of three first predictions and three first equipment checks using a fresh predictor for each, with fitting excluded. It also reports the mean time and ordered labels for 120 queries on a warmed predictor per design. Compare labels at fixed seeds before comparing timings. Use the same hardware, backend dependencies and single-thread controls on both checkouts. The command is a diagnostic and has no time threshold.

## Repeat the optimizer searches from case 63

[replay_searches.py](replay_searches.py) generates the inputs from a fixed seed. It runs the optimizer, checks the returned coordinates against the fitted ranges and computes leverage by rational elimination on the stored rows. The boundary flag uses the lower threshold of 1 − 10⁻⁹. Support uses the upper threshold of 1 + 10⁻⁹. Record and compare on the same host with the same numerical libraries.

```sh
record=$(mktemp)
PYTHONPATH="$PWD/backend:$KIT" "$APP/backend/.venv/bin/python" -B "$KIT/cloud/replay_searches.py" --record "$record"
PYTHONPATH="$APP/backend:$KIT" "$APP/backend/.venv/bin/python" -B "$KIT/cloud/replay_searches.py" --compare "$record"
```

The two runs on each platform accepted the same 299 of 318 synthetic designs. Each accepted fit supplied one minimization and one maximization. The script checks the completed search set and fails the comparison if a flag is wrong or a chosen point lies outside support.

| Platform | Baseline wrong flags | Baseline outside | Combined wrong flags | Combined outside | Changed settings | Worse estimates |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| macOS arm64 | 86 | 0 | 0 | 0 | 93 | 6 |
| Linux x86-64 | 59 | 1 | 0 | 0 | 113 | 13 |

The last two columns compare both coordinates on the combined fit. A worse estimate means a lower predicted value for a maximum or a higher one for a minimum. Every worse pair differed by less than 10⁻⁹ in normalized objective units and lacked a covariance error bound. One of the Linux baseline choices was outside support.

For example, minimizing on the macOS sample `slope 2^18, design 3` changed the estimate from 26.44448 to 44.69443. Both points were supported. The normalized difference was about 2.24 × 10⁻¹¹, within the [documented tie tolerance](../../../docs/contracts/study-effects.md#response-surfaces-predictions-and-confirmation-runs). A correct boundary flag alone cannot establish the quality of the chosen setting. These deliberately ill-conditioned samples give no estimate of how often such ties occur.

## Case catalog

The catalog preserves the original 64 identifiers. Use it to look up a case. An entry here does not indicate that a job is pending or that its result has been reproduced.

| Cases | Coverage |
| --- | --- |
| [01–16](checks-01-16.md) | Sizing, equivalence, statistical decisions, display and grid behavior |
| [17–32](checks-17-32.md) | Identifiability, regression, allocation, search and Lean extensions |
| [33–48](checks-33-48.md) | Support, box comparisons, runtime, coding and residuals |
| [49–64](checks-49-64.md) | Formal results, independent reproduction and combined checks |

### Where to extend the current work

- **33–38, 59, 62–64.** Compare point and box decisions against an independent calculation. Include a case just outside the threshold, multiple varying factors and a legitimate near-boundary interior control. Measure setup and search costs before considering adoption. Check the exact treatment of deficient or very wide matrices.
- **39–42, 49.** Separate rounding before the fit from the geometry of the fitted model. Check that the pure-error and residual calculations use the same response vector and nested spaces. See [NestedRSS](../NestedRSS.lean) and [the independent calculation](../residual_oracle.py).
- **13, 25, 28, 31, 32, 50.** Start from [WidthFloor](../WidthFloor.lean), [Press](../Press.lean), [GridRegret](../GridRegret.lean), [FitClearance](../FitClearance.lean), [Reparameterize](../Reparameterize.lean), [RowOrder](../RowOrder.lean) and [CornerMaximum](../CornerMaximum.lean). Check the connection between the theorem hypotheses and actual calls.
- **57.** Validate extracted result folders with [the collector](collect_results.py). It checks the reported evidence structure. Independently reproduce the calculation before accepting its conclusion.

### Evidence format

Use synthetic inputs. Keep the original application and the comparison copy separate. Read the relevant specification in docs/contracts before interpreting a disagreement. An unresolved certificate cannot establish impossibility. A fitted-model inequality cannot establish a future observation.

Put each report and its code in a directory named for the case, such as `33-point-correction`. Record a complete revision, actual commands, a control that detects an incorrect answer, assumptions and limits. Distinguish measured results from drafts. Leave `review` pending until another reviewer has reproduced the result. Record failures as well as successes.

The statuses are `verified`, `discrepancy`, `inconclusive` and `blocked`. For executed cases use `tested = matched + mismatched`. Use this structure for result.json.

```json
{"id":"33","base":"<full Git SHA>","status":"inconclusive","claim":"<precise rule>","entrypoint":"<public function or theorem>","commands":[],"tested":0,"matched":0,"mismatched":0,"controls":{"run":0,"caught":0},"artifacts":[],"assumptions":[],"limitations":[],"review":"pending"}
```

Run these from the directory containing this file. The collector reads reports without executing their commands. It flags results from other revisions for separate review.

```sh
python3 -B -m unittest -q test_results
python3 -I -B collect_results.py "$RESULTS" --json
```

## Common numerical fixtures

Recompute the reference on each platform. For A–C use independent rows in listed order, numeric coding, raw response `(7*i) mod 5` indexed from zero, 0.05 test level and power 0.8. Use integer row labels padded to five digits. Inspect `effects/fit/{design,ols,ols_certify,predictions,equipment,equipment_bounds,optimum}.py` and `exact_design.py`. The explicit numeric path constructs StudyEffectsDesign and calls fit_effects_design. Recheck final decisions through named_prediction or check_equipment_setting where possible.

For a full-rank design X and row x, let G = XᵀX and h(x) = xᵀG⁻¹x. The support threshold is the maximum h over training rows multiplied by **1000000001/1000000000**. Also apply the documented range, categorical and execution-block checks. Compare stored binary64 rows as exact fractions separately from the intended natural decimal values.

Record the covariance gate independently. Its 10⁻⁸ cap applies to the factor and excludes stored training leverage and floating query evaluation. Machine-dependent failures on a constructed design do not estimate prevalence.

### Fixture A — False rejection candidate

One numeric factor with levels 0, 1, 1, 10000000 and a full quadratic. Query the training point 0. Repeat with 33554432 as the final level. A three-column fit with three distinct levels interpolates each level mean, so the singleton at 0 has leverage one.
### Fixture B — False acceptance candidate

Main effects on (A,B) = [(1,1048576),(2,2097150),(0,2),(4,4194304),(0,0),(-4,-4194304)]. Use the query strings -2.5 and -2621441.289692420592648498. Centers are zero and half ranges are 4 and 4194304. Check immediate floating neighbors, honest interior/exterior controls and all 720 row permutations if affordable.
### Fixture C — Positive-width box

Repeat the following ordered eight rows 16 times as independent units, in order. Use [(-4,-4194304),(-1,-1048577),(3,3145728),(-3,-3145726),(-3,-3145726),(0,1),(4,4194304),(3,3145729)]. Use main effects with A = 0.5 with zero width. B = 524290.287955870810267322 with half width 0.000000001. Determine the minimum and maximum leverage throughout by checking endpoints and the quadratic vertex.
### Fixture D — Nested projections

Iterate b, a, c in {0,1} in that order. b is the block, a and c are numeric factors. Use main effects and observations offset + (3b + 4a + 7c + j·a·c)/10. Form these in decimal before converting. Try (offset,j) = (5000,0) and (10000,2).

Compare decimal and binary interpretations. For a fixed response and nested model spaces, pure-error sum of squares cannot exceed residual sum of squares.
### Fixture E — Decimal midpoint

Use midpoint 0, half range 3 and natural input string 1.00000000000000002775557561562791351059. Compare the exact fraction rounded once to binary64 with decimal division at precision 28 followed by binary64 conversion. Verify whether callers admit the input and whether the final decision changes.
