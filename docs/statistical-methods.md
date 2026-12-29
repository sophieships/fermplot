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

## Coding, conditioning, and linear algebra

- **Factor coding and aliasing:** central composite designs code factorial points to `±1`
  and axial points to `±α` per Myers, Montgomery, and Anderson-Cook (*Response Surface
  Methodology*, 3rd ed., Ch. 7); hierarchy and aliasing follow Montgomery (*Design and
  Analysis of Experiments*, 8th ed., Ch. 6 & 8).
- **Rank, conditioning, QR preconditioning, and refinement:** nonzero design columns are
  scaled to unit Euclidean norm before SVD or QR conditioning per Belsley, Kuh, and
  Welsch (*Regression Diagnostics*, 1980, Ch. 3; [Wicklin][wicklin]). The design planner
  gates prospective scores at column-normalized condition number `κ ≤ 100` on the retained
  rank to bound collinearity-driven variance inflation rather than binary64 floating-point
  rounding, then transforms weights, variances, and estimability back to original design
  coordinates. Numerical rank and right-preconditioned QR follow
  [Golub and Van Loan (4th ed., Ch. 5)][golub] with iterative residual refinement
  ([Björck, 1967][bjorck]).
- **Exact checks and numerical bounds:** exact tie, contact, and normal-equation checks
  use fraction-free elimination ([Bareiss, 1968][bareiss]) and p-adic lifting
  ([Dixon, 1982][dixon]; [Monagan, 2004][monagan]). Floating-point bounds and special
  functions follow [Goldberg (1991)][goldberg], [Higham][higham], [Horn and Johnson][horn],
  [Moore, Kearfott, and Cloud][moore], [Stewart (1977)][stewart], Abramowitz and Stegun
  (§§6.6, 26.6), and [NIST DLMF 4.24.E3][dlmf-4-24-3] /
  [8.17.E20][dlmf-8-17-20]–[E21][dlmf-8-17-21].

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

[wicklin]: https://blogs.sas.com/content/iml/2020/01/29/collinearity-diagnostics-centering.html
[golub]: https://www.press.jhu.edu/books/title/10678/matrix-computations
[bjorck]: https://doi.org/10.1007/BF01939321
[bareiss]: https://doi.org/10.1090/S0025-5718-1968-0226829-0
[dixon]: https://doi.org/10.1007/BF01459082
[monagan]: https://doi.org/10.1145/1005285.1005321
[goldberg]: https://doi.org/10.1145/103162.103163
[higham]: https://doi.org/10.1137/1.9780898718027
[horn]: https://doi.org/10.1017/CBO9781139020411
[moore]: https://doi.org/10.1137/1.9780898717716
[stewart]: https://doi.org/10.1137/1019104
[dlmf-4-24-3]: https://dlmf.nist.gov/4.24.E3
[dlmf-8-17-20]: https://dlmf.nist.gov/8.17.E20
[dlmf-8-17-21]: https://dlmf.nist.gov/8.17.E21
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
