# Effects reference calculations

The fixtures use planted polynomials, seeded PCG64 normal errors, and responses
rounded to three decimal places. Each fixture records its supplied units, model
choices, truth, seed, and the generator commit and library versions.

| Module | Method |
| --- | --- |
| `designs.py` | Generates factorials, fractions, Plackett–Burman, central composite, Box–Behnken, and definitive screening designs. Computes numeric codes in Decimal from all supplied levels before converting to binary64. |
| `datasets.py` | Defines the planted polynomials, run order, blocks, missing responses, and noise draws. |
| `closed_form.py` | Uses Hadamard contrasts for orthogonal designs and partial contrasts for unequal designs. Groups replicates and adjusts for blocks within groups. Computes the run-mean curvature formula and the adjusted center contrast. |
| `least_squares.py` | Fits in natural units by SVD and maps coefficients and covariance to coded units. Type II tests compare nested fits that omit the strict multiples of the tested monomial. |
| `power.py` | Solves for the detectable effect using the two symmetric noncentral t survival probabilities. Squared t and noncentral F give the independent power check. |
| `predictions.py` | Gives equal-weight block means, pointwise confidence intervals, one-run intervals by block, and limit verdicts. |
| `hull.py` | Checks membership with normalized facets and an independent Euclidean projection onto the fitted points' convex hull. |
| `optimum.py` | Enumerates simplex faces and verifies the optimum with a grid and local refinement. |
| `equivalence.py` | Computes pooled TOST for exactly two unblocked groups and model-contrast TOST otherwise. |
| `statsmodels_check.py` | Fits coded OLS models, compares explicit nested models, and obtains effect intervals from linear contrasts. |
| `backend/tests/independent_check.py` | Builds a separate coded design from fixture text and checks the fit, Type II tests, pure error, lack of fit, and curvature. |
| `__main__.py` | Writes deterministic JSON with binary64 round-trip precision. |

The alias matrix has main-effect rows and two-factor interaction columns. A separate
correlation table also records exact interaction pairs in regular fractions. Both
tables omit zeros. Plackett–Burman unused-column contrasts match rows by factor
settings. Screening means the full two-factor fit lacks rank or residual degrees
of freedom.

The curvature test adds a center indicator to an additive block and a separate
mean for each distinct non-center point. Before adding the indicator, each center
has the equal-weight mean of the distinct corners in its categorical combination.
Both models must gain one rank, and the curvature contrast must be orthogonal
to block, main-effect, and two-factor columns within relative tolerance 1e-9.
The fixtures also give the main-effects-relative and run-mean sums of squares.

Residual sums of squares come from fitted residuals. A residual RMS at or below
1e-12 of the response RMS counts as zero.

The region rule uses a box of fitted numeric ranges for main-effects and
two-factor models. Models with squares use a convex hull of fitted coordinates
for each categorical combination. The facet and point-only Euclidean distance
checks each use a tolerance of 1e-9 coded units.

The optimum search supports up to five numeric factors. Only fitted responses
qualify an optimum for the run label. Its intervals are pointwise at the chosen
point. With blocks, the mean and its confidence interval describe the average
block. One-run prediction intervals use the observed blocks separately, and
the worst block determines each limit verdict.

Categorical levels sort numerically when all labels represent finite decimals
and alphabetically otherwise. The first level is the reference. Models with
no residual df refuse before the rank check. Aliased interactions retain their
own diagnostic field.

From `backend/`, regenerate both sets of numbers with the optional dependency group.

```sh
uv run --locked --no-dev --group reference python -m scripts.effects_reference \
  --statsmodels --out tests/fixtures/effects_reference
```

Pass the recorded `--commit` to retain the generator commit when rerunning from a
later checkout. Omit `--statsmodels` and `--group reference` to generate the closed-form
values alone. The defaults are `--test-level 0.05 --power 0.80`. The unit tests
compare numeric results at relative tolerance 1e-9 and absolute tolerance 1e-12.
The relative tolerance for p-values is 1e-8.
The coded location tolerances are 1e-7 for exact results and 1e-6 for the
grid-refined check. The grid check evaluates intervals at its own optimum.

## Public method references

- NIST/SEMATECH e-Handbook of Statistical Methods, sections 1.3.5.18 and 5.3.3.4–5.3.3.5, covers two-level contrasts, regular fractions, and screening alias patterns. [Yates algorithm](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35i.htm), [fractional factorial designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri334.htm), [Plackett–Burman designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri335.htm).
- Douglas C. Montgomery, *Design and Analysis of Experiments*, 10th edition, sections 6.8, 7.4, 8.5, and 10.8, covers center points, block confounding, aliases, and lack of fit. NIST sections 5.3.3.7 and 4.4.4.6 give the public method details for center points and lack of fit. [Center points](https://www.itl.nist.gov/div898/handbook/pri/section3/pri337.htm), [Lack of fit](https://www.itl.nist.gov/div898/handbook/pmd/section4/pmd446.htm).
- Plackett and Burman (1946), *The Design of Optimum Multifactorial Experiments*, gives the cyclic generator orientation. [DOI 10.1093/biomet/33.4.305](https://doi.org/10.1093/biomet/33.4.305).
- Jones and Nachtsheim (2011) give the definitive screening design properties. Schuirmann (1987) gives the two one-sided tests. [DOI 10.1080/00224065.2011.11917841](https://doi.org/10.1080/00224065.2011.11917841), [DOI 10.1007/BF01068419](https://doi.org/10.1007/BF01068419).
- The SciPy noncentral t and noncentral F definitions establish the squared-statistic identity for two-sided power. [Noncentral t](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.nct.html), [noncentral F](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.ncf.html).
- The evidence file gives the surface design, interval, optimization, and equivalence method references. [Effects reference evidence](../../../docs/evidence/2026-12-05-effects-reference.md).
