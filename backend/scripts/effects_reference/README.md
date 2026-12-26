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
| `predictions.py` | Predicts for the average or named block and gives pointwise confidence intervals, prediction intervals for a mean of new runs, one-sided bounds, and limit verdicts. |
| `leverage.py` | Checks fitted ranges and categorical combinations, then compares the setting's `leverage` with the `max_leverage` of the fitted runs. |
| `optimum.py` | Screens a coded grid by `leverage` and refines extrema with multistart SLSQP. |
| `equivalence.py` | Computes pooled TOST for exactly two unblocked groups and model-contrast TOST otherwise. |
| `statsmodels_check.py` | Fits coded OLS models, compares explicit nested models, and checks effect and prediction intervals. |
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

The reference fits subtract a common response before fitting and restore it for
intercepts and predictions. Log fits use decimal log ratios. The fixture generators
treat projection noise up to 1e-12 of the centered response RMS as zero.

Support uses each response's fitted numeric ranges, including axial points,
and requires a fitted categorical combination. The setting's `leverage`
must be at most the `max_leverage` of the fitted runs times `1 + 1e-9`. A setting has the
status `tested` when a fitted unit in its categorical combination has
the same value in every coded coordinate. For a named block, the run must be in that block.

The optimum search uses the fitted box and the `leverage` constraint for each
fitted categorical combination. It starts SLSQP from the best grid points,
each distinct fitted point, the box center, and the stationary point when
supported. For the search, divide both the linear and quadratic coefficients
by their largest absolute value when it is positive. The search compares means
on this common scale, then reports the prediction and pointwise intervals on
the original response scale.

Predictions average blocks equally by default. Probes can specify a block and
a run count. The two-sided prediction interval uses `1/m` for the noise
variance of a mean of `m` new runs. Limit verdicts use the block-averaged
prediction for one new run. A single limit uses one-sided bounds and a range
uses the two-sided interval.

Pass requires strict containment. An interval
fully outside the limit, including endpoint equality, fails.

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

The optimum's coded location tolerance is 1e-6. The natural-unit SVD check
evaluates intervals at its own optimum, and statsmodels checks the intervals
at the coded fit's optimum.

## Public method references

- NIST/SEMATECH e-Handbook of Statistical Methods, sections 1.3.5.18 and 5.3.3.4–5.3.3.5, covers two-level contrasts, regular fractions, and screening alias patterns. [Yates algorithm](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35i.htm), [fractional factorial designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri334.htm), [Plackett–Burman designs](https://www.itl.nist.gov/div898/handbook/pri/section3/pri335.htm).
- Douglas C. Montgomery, *Design and Analysis of Experiments*, 10th edition, sections 6.8, 7.4, 8.5, and 10.8, covers center points, block confounding, aliases, and lack of fit. NIST sections 5.3.3.7 and 4.4.4.6 give the public method details for center points and lack of fit. [Center points](https://www.itl.nist.gov/div898/handbook/pri/section3/pri337.htm), [Lack of fit](https://www.itl.nist.gov/div898/handbook/pmd/section4/pmd446.htm).
- Plackett and Burman (1946), *The Design of Optimum Multifactorial Experiments*, gives the cyclic generator orientation. [DOI 10.1093/biomet/33.4.305](https://doi.org/10.1093/biomet/33.4.305).
- Jones and Nachtsheim (2011) give the definitive screening design properties. Schuirmann (1987) gives the two one-sided tests. [DOI 10.1080/00224065.2011.11917841](https://doi.org/10.1080/00224065.2011.11917841), [DOI 10.1007/BF01068419](https://doi.org/10.1007/BF01068419).
- The SciPy noncentral t and noncentral F definitions establish the squared-statistic identity for two-sided power. [Noncentral t](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.nct.html), [noncentral F](https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.ncf.html).
- The evidence files give the methods for surface designs, equivalence, support, prediction intervals, and optimization. [Effects reference evidence](../../../docs/evidence/2026-12-05-effects-reference.md), [prediction evidence](../../../docs/evidence/2026-12-07-effects-reference-predictions.md).

## Constrained Box–Behnken reference

The candidate tests use a synthetic yield surface and an acetate upper limit of 0.64.
R 4.4.2 gives a boundary yield of 5.985182477 where leverage reaches 0.75 and the
one-sided upper bound reaches 0.64. Strict containment requires a point just inside.
Solve for B on the branch B ≤ C at each A, then maximize yield along this intersection.
The upper endpoint of a central 90% prediction interval is the one-sided 95% bound.

```r
d <- subset(expand.grid(A=-1:1,B=-1:1,C=-1:1), A^2+B^2+C^2==2)
d <- rbind(d, data.frame(A=rep(0,3),B=0,C=0))
y <- lm(5 - 2*A + B + C + A*B ~ (A+B+C)^2 + I(A^2)+I(B^2)+I(C^2), d)
z <- update(y, 3+A+B+C+c(rep(0,12),-.1,0,.1) ~ .)
V <- solve(crossprod(model.matrix(z)))
h <- function(a,b,c) {
  u <- c(1,a,b,c,a*a,b*b,c*c,a*b,a*c,b*c)
  drop(u %*% V %*% u)
}
stopifnot(all.equal(as.numeric(hatvalues(z)),mapply(h,d$A,d$B,d$C)))
m <- max(hatvalues(z))
s <- .64-3-qt(.95,df.residual(z))*sigma(z)*sqrt(1+m)
bc <- function(a) {
  b <- uniroot(function(b) h(a,b,s-a-b)-m, c(-1,(s-a)/2),tol=1e-13)$root
  c(a,b,s-a-b)
}
yield <- function(p) predict(y,data.frame(A=p[1],B=p[2],C=p[3]))
a <- optimize(function(a) yield(bc(a)),c(-.9198,-.91),maximum=T,tol=1e-11)$maximum
p <- bc(a)
options(digits=14)
print(p)
check <- function(p) {
  x <- data.frame(A=p[1],B=p[2],C=p[3])
  c(p,estimate=yield(p),h=h(p[1],p[2],p[3]),predict(z,x,interval="prediction",level=.90))
}
print(rbind(check(p),check(round(p,1)),check(round(p,2)),check(round(p,3))))
print(2*qt(.975,df.residual(z))*sigma(z)*sqrt(1+1/nrow(d)))
```

Rounding all three factors to tenths gives an upper bound of 0.667107841 at
leverage 0.719343750. Rounding to hundredths gives 0.638654489 at leverage
0.751317418, beyond the supported region. The minimum two-sided width bound
is 0.335819405.
