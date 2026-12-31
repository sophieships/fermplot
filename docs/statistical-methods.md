# fermPlot statistical methods and experimental design

Published statistical methods, linear-algebra conventions, and literature references behind
fermPlot's Experiment Effects (`backend/app/services/effects/`), design planning and sizing
(`backend/app/services/design_planner/`), and calibration simulations
(`backend/scripts/study_calibration/`). Bioprocess scalar, balance, closure, and off-gas
methods live in [`docs/scientific-methods.md`](scientific-methods.md).

Statistical engines refuse rather than fabricate estimates when a design lacks rank,
residual degrees of freedom, or required strata. Authoritative schemas, refusal codes,
and numerical tolerances live in the backend modules and their `@pytest.mark.reference`
tests.

## Reference runs (golden batch)

A workspace set stores the IDs of 1–48 selected references, separate from the target.
Editing the name or membership advances the revision. The audit log records the actor
and the old and new selections. Each read uses one current snapshot. An archived
member blocks comparison until it is removed or restored, or the reader chooses
another set. No saved treatment result or study model changes.

- Match Compare panels by metric and version, unit, method, basis, channel or assay,
  and elapsed or event-relative frame. Use good and suspect readings. Withhold a run
  from a panel if the alignment cannot place it or multiple eligible series compete.
- Evaluate differences at every actual target reading, before reducing the plot.
  Interpolate between neighboring values by the two-node
  [Lagrange formula](https://dlmf.nist.gov/3.3.E1). Never extrapolate or bridge
  unavailable readings, conflicting duplicates or excluded quality. As in treatment
  comparisons, break channel gaps over four times the median positive interval.
  Assays follow sample collection times without a regular cadence assumption.
  For channels classified at their recorded metric version as inlet gas setpoints
  or feed rates, use the previous value within a valid bracket
  ([zero-order hold](https://www.mathworks.com/help/ident/ug/input-intersample-behavior-for-continuous-time-estimation.html)).
  Unclassified channels use linear interpolation even if their labels suggest steps.
  A step from 2 to 8 can therefore differ from a straight line by up to 6 units.
- The plot uses at most 1,000 grid points per panel. Use the union of sample times
  when it fits and the regular treatment grid otherwise, reserving space for trace
  endpoints and listed readings. Break the band unless at least three references
  span the entire interval without a gap. Show up to 1,000 measured assay points per
  trace, keeping bucket extrema on dense series.
- Count distinct contributing references at each time. With three or more, show the
  [median](https://www.itl.nist.gov/div898/handbook/eda/section3/eda351.htm)
  (average the middle two for even counts) and endpoints of the observed
  [range](https://www.itl.nist.gov/div898/handbook/eda/section3/eda356.htm).
  Three is a display convention so a middle observation can differ from both extremes.
  With fewer, show individual traces only. The range describes this selection and
  supplies no statistical control limits or quality decisions.
- For assays, if either edge depends entirely on interpolated samples, group a
  potential departure under **Between reference samples** with the bracketing times.
  Exclude it from outside counts and markers. An observation tied at the edge
  establishes it directly. For example, values 1 and 9 at 0 and 24 h interpolate to
  5 at 12 h, but a measured 3 at 12 h alone cannot establish a departure.
- Treat readings within four binary64 steps of the edge as equal. Measure the step
  at the largest absolute value among the reading, edge and both endpoints of
  every contributing linear interpolation. On a fall from 10 to 0 over 10 h,
  rounding at the scale of 10 can affect the computed 0.1 at 9.9 h.
  Count all remaining departures. In each panel show the 25 largest absolute
  differences per group (earliest first on ties) and report how many remain.
  Only the displayed outside readings receive markers.
  The signed difference is the reading minus the nearest boundary. For example,
  references 3, 5, 7 and 9 at 1 h give a median of 6 and a reading of 10 is 1 above.
  At an unsupported time no difference is reported.

## Coding, conditioning, and linear algebra

- **Factor coding and aliasing:** central composite designs code factorial points to `±1`
  and axial points to `±α` per Myers, Montgomery, and Anderson-Cook (*Response Surface
  Methodology*, 3rd ed., Ch. 7); hierarchy and aliasing follow Montgomery (*Design and
  Analysis of Experiments*, 8th ed., Ch. 6 & 8).
- **Rank, conditioning, and binary64 QR:** nonzero design columns are scaled to unit
  Euclidean norm before SVD conditioning (`column_normalized_svd`) and QR factorization per
  Belsley, Kuh, and Welsch (*Regression Diagnostics*, 1980, Ch. 3; [Wicklin][wicklin]) and
  [Golub and Van Loan (4th ed., Ch. 5)][golub]. The design planner gates prospective scores
  at column-normalized condition number `κ ≤ 100` on the retained rank to bound
  collinearity-driven variance inflation, then transforms weights, variances, and estimability
  back to original design coordinates. Experiment Effects fits centered responses (`y - origin`,
  with `math.fsum` for order-independent replicate means) using IEEE 754 binary64
  column-scaled QR (`numpy.linalg.qr` and triangular solve), warns above `κ = 100` naming the
  collinear factors, and refuses above `κ = 10^6` (`collinear_design`) as a numerical
  safeguard verified against NIST StRD linear-model reference datasets.
- **Zero-variance floor and decision boundaries:** in every error stratum (overall residual,
  pure error, split-plot whole-plot residual, and leave-one-out deleted outlier residual),
  residual SD `≤ 10^-9 × spread` is reported as no measurable residual variation; point
  estimates are kept while hypothesis tests and intervals for that stratum are withheld.
  Hypothesis tests use standard strict `< α` on binary64 QR without rational tie-breaking.
  Floating-point interval bounds and special functions follow [Goldberg (1991)][goldberg],
  [Higham][higham], [Horn and Johnson][horn], [Moore, Kearfott, and Cloud][moore],
  [Stewart (1977)][stewart], and Abramowitz and Stegun (§§6.6, 26.6).

## Principal component analysis in Compare

Use **Run similarity (PCA)** to compare 3–48 runs on 2–32 numeric variables. A point
represents one run. Nearby points have similar scores on the first two axes. Other axes
can still separate them. Similarity alone cannot show cause.

- Each declared result uses the current eligible value from the home study summary.
  Each planned or recorded condition uses its own factor version. Categorical conditions
  can color points. An absent color level leaves a run in the analysis.
- Final, minimum, maximum and sample mean use the run list's full-resolution channel
  summaries over the whole run. Good and suspect readings count. Multiple eligible series,
  a tie for the final reading, or incompatible units or metric versions withhold the
  affected values. The selected channels together can contain up to 4,320,000 readings.
- Review missing cells first, then change the selection, drop every incomplete run, or
  drop every incomplete variable. No values are imputed. The fit requires at least
  three complete rows, two nonconstant columns and rank at least two. Remove any
  constant column before fitting. Treat a column as constant when its sample SD is
  at most `10⁻⁹` times its largest absolute value. This keeps tiny differences in
  the mean of an unchanged setpoint from receiving full weight.

Following [Smith (2002), §3.1][smith-pca], subtract each column mean. By default divide
each centered column by its sample SD (denominator `n − 1`). Center only uses a divisor
of one, so a change of units can change the plot. For the resulting matrix
`Z = U S Vᵀ`, loadings are columns of `V`, scores are `Z V`, and explained variance
fractions are `s² / Σ s²`. Orient each axis so the first selected variable within
`10⁻¹²` of the largest absolute loading has a positive loading. This resolves rounding
ties for two standardized variables. Equal singular values admit multiple rotations.

For a selected row `z`, let `t` be its two plotted scores and `P` the corresponding
loading columns. The table compares the observed difference from the cohort mean with
the two-axis reconstruction `r = t Pᵀ` multiplied by the column divisors to restore
the original units. The signed contribution `zⱼ rⱼ` follows the partial decomposition
in [Van den Kerkhof et al. (2013), equation 10][pca-pd] with `M = P Pᵀ`. The terms
sum to `z M zᵀ = t₁² + t₂²`, the squared distance to the plot center. A negative term
offsets other variables. Rank by absolute contribution. The distance outside the
plot is `‖z − r‖₂`, the square root of the residual sum of squares. Compare it with
the mean distance across runs to see differences hidden by the two-axis view.
This comparison sets no alarm threshold.

[Reference tests](../backend/tests/test_principal_components.py) check Smith's figures
3.1 and 3.3 and the [scikit-learn PCA example][sklearn-pca]. For unit variance,
the [32-row R mtcars data][pca-cars] reproduce the loadings in [Essential R][pca-r]
and the variance fractions in [Fieller, §2.1.10][pca-fieller]. An independent
[statsmodels PCA][statsmodels-pca] eigendecomposition checks 20 runs by 15 variables.
The CSV records the comparison and PCA versions, selection, revisions, fingerprints,
exclusions and variance fractions alongside the fitted rows.

## Inference and model families

- **Type II ANOVA, marginal means, and prediction intervals:** Type II sums of squares
  follow [Langsrud (2003)][langsrud]; equal-grid estimated marginal means follow
  [Searle, Speed, and Milliken (1980)][searle]; prediction intervals `s√(1 + h)` follow
  Montgomery, Peck, and Vining (Ch. 3). Censoring follows the order-statistic gate in
  Helsel (2005), *Nondetects and Data Analysis*.
- **Saturated two-level screening:** follows [Lenth (1989)][lenth] with half-normal
  plotting positions from [Daniel (1959)][daniel].
- **Balanced split-plot designs:** follow [Jones and Nachtsheim (2009)][jones] and
  Montgomery (*Design and Analysis of Experiments*, 8th ed., Ch. 14), with
  [Satterthwaite (1946)][satterthwaite] approximate degrees of freedom for cross-stratum
  means.
- **Multiple comparisons:** two-level factors and block contrasts use pointwise intervals.
  Multi-level factors use [Dunnett (1955)][dunnett] (declared control), Hsu's MCB
  ([Hsu, 1984][hsu]; [Edwards and Hsu, 1983][edwards-hsu]) when optimizing without control
  or response limits, and Tukey–Kramer ([Kramer, 1956][kramer]) otherwise. Multivariate-`t`
  quantiles combine exact rank-2 angular integration ([Liu et al., 2013][liu]), trivariate
  correlation integration ([Plackett, 1954][plackett]; [Borell, 1975][borell];
  [Genz, 2004][genz]), and scrambled Sobol draws
  ([Edwards and Berry, 1987][edwards-berry]).
- **Equivalence, surfaces, and confirmations:** TOST equivalence follows
  [Schuirmann (1987)][schuirmann]; canonical quadratic surface analysis follows
  [NIST Appendix 5D][nist-5d]; independent confirmation runs follow
  [NIST pri46][nist-pri46].

## Design planning, sizing, and calibration

- **Design catalog and deletion updates:** catalog layouts (Plackett–Burman, Box–Behnken,
  face-centered CCD, mirror foldover, and mixed factors) follow
  [NIST design catalog][nist-pri33] ([foldovers][nist-pri3381]), the
  [JMP DOE guide][jmp-doe], and [Xiao, Lin, and Bai (2012)][xiao] for definitive screening
  designs. Efficiency bounds and single-run deletion updates follow
  [Kiefer and Wolfowitz (1960)][kiefer], [Elfving (1952)][elfving],
  [Cook and Wong (1994)][cook], and [Sherman–Morrison][sherman] (verified in
  [`verification/support/Deletion.lean`](../verification/support/Deletion.lean)).
- **Run-count sizing and power:** follow [Browne (1995)][browne],
  [NIST chi-square variance pivot][nist-eda358], [NIST replicated designs][nist-pmd446],
  [Beal (SAS/STAT power)][sas-beal], and [Schuirmann and Phillips][sas-sp].
- **Selection-coverage calibration:** follows [Morris, White, and Crowther (2019)][morris]
  and [NIST prediction][nist-pmd512], [Bonferroni][nist-prc473], and
  [Wilson][nist-prc241] intervals.

[pca-pd]: https://skoge.folk.ntnu.no/prost/proceedings/ecc-2013/data/papers/0912.pdf#page=2
[pca-r]: https://online.stat.psu.edu/statprogram/sites/statprogram/files/EssentialR.pdf#page=83
[pca-fieller]: https://people.stat.sc.edu/hansont/stat730/Fieller2011.pdf#page=107
[pca-cars]: https://vincentarelbundock.github.io/Rdatasets/csv/datasets/mtcars.csv
[smith-pca]: https://www.cs.toronto.edu/~fleet/courses/C11/Handouts/pca-smithTutorial.pdf
[sklearn-pca]: https://scikit-learn.org/stable/modules/generated/sklearn.decomposition.PCA.html
[statsmodels-pca]: https://www.statsmodels.org/stable/generated/statsmodels.multivariate.pca.PCA.html
[wicklin]: https://blogs.sas.com/content/iml/2020/01/29/collinearity-diagnostics-centering.html
[golub]: https://www.press.jhu.edu/books/title/10678/matrix-computations
[goldberg]: https://doi.org/10.1145/103162.103163
[higham]: https://doi.org/10.1137/1.9780898718027
[horn]: https://doi.org/10.1017/CBO9781139020411
[moore]: https://doi.org/10.1137/1.9780898717716
[stewart]: https://doi.org/10.1137/1019104
[langsrud]: https://doi.org/10.1023/A:1023260610025
[searle]: https://doi.org/10.1080/00031305.1980.10483031
[lenth]: https://stat.cmu.edu/technometrics/80-89/VOL-31-04/v3104469.pdf
[daniel]: https://doi.org/10.1080/00401706.1959.10489866
[jones]: https://doi.org/10.1080/00224065.2009.11917790
[satterthwaite]: https://pubmed.ncbi.nlm.nih.gov/20287815/
[dunnett]: https://doi.org/10.1080/01621459.1955.10501294
[hsu]: https://doi.org/10.1214/aos/1176346732
[edwards-hsu]: https://doi.org/10.1080/01621459.1983.10477047
[kramer]: https://doi.org/10.2307/3001469
[liu]: https://doi.org/10.1016/j.csda.2012.06.007
[plackett]: https://doi.org/10.1093/biomet/41.3-4.351
[borell]: https://doi.org/10.1007/BF02018814
[genz]: https://doi.org/10.1023/B:STCO.0000035304.20635.31
[edwards-berry]: https://doi.org/10.2307/2531545
[schuirmann]: https://doi.org/10.1007/BF01068419
[nist-5d]: https://www.itl.nist.gov/div898/handbook/pri/section5/pri5314.htm
[nist-pri46]: https://www.itl.nist.gov/div898/handbook/pri/section4/pri46.htm
[nist-pri33]: https://www.itl.nist.gov/div898/handbook/pri/section3/pri33.htm
[nist-pri3381]: https://www.itl.nist.gov/div898/handbook/pri/section3/pri3381.htm
[jmp-doe]: https://www.jmp.com/content/dam/jmp/documents/en/support/jmp161/doe-guide.pdf#page=92
[xiao]: https://doi.org/10.1080/00224065.2012.11917877
[kiefer]: https://doi.org/10.4153/CJM-1960-030-4
[elfving]: https://doi.org/10.1214/aoms/1177729442
[cook]: https://doi.org/10.1080/01621459.1994.10476794
[sherman]: https://doi.org/10.1214/aoms/1177729893
[browne]: https://doi.org/10.1002/sim.4780141709
[nist-eda358]: https://www.itl.nist.gov/div898/handbook/eda/section3/eda358.htm
[nist-pmd446]: https://www.itl.nist.gov/div898/handbook/pmd/section4/pmd446.htm
[sas-beal]: https://support.sas.com/documentation/onlinedoc/stat/121/power.pdf#page=161
[sas-sp]: https://support.sas.com/documentation/cdl/en/statug/68162/HTML/default/statug_power_details74.htm
[morris]: https://doi.org/10.1002/sim.8086
[nist-pmd512]: https://www.itl.nist.gov/div898/handbook/pmd/section5/pmd512.htm
[nist-prc473]: https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm
[nist-prc241]: https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm
