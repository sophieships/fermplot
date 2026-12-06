# Effects surface calibration, 2026-12-06

The calibration measures false calls for lack of fit and curvature, lack-of-fit
power, and interval coverage on unblocked numeric designs A, D, and E. It ran on
commit `c75e62f07570636db0b4afd060318c9a44b0b34a` with Effects model version 9,
NumPy 2.3.5, and SciPy 1.16.3.

## Method

Run from `backend/` with `surface_results` set to a fresh output JSON path.

```sh
/usr/bin/time -p env VECLIB_MAXIMUM_THREADS=1 OPENBLAS_NUM_THREADS=1 \
  uv run --no-sync python -m scripts.study_calibration.surfaces \
  --campaigns 6000 --base-seed 2207000000 --out "$surface_results"
```

Each design has 6,000 campaigns under the correct model. A and D also have 6,000
campaigns each under their departures. Each response adds independent
normal noise with mean 0 and standard deviation 0.25. The instrument uses PCG64
and the seed `2207000000 + 96 × index + 32 × stream + slot`, with zero-based
campaign indices and streams A = 0, D = 1, E = 2. Slot 1 supplies the run errors
and two further errors for new runs at the fixed probes. Slot 2 supplies the
departure run errors.

All equations use the production codes `(value − center) / half-range`.

| Design | Runs and fitted model | True mean | Departure added to the mean |
| --- | --- | --- | --- |
| A | 2³ factorial and four centers, main effects and two-factor interactions | `5.71 + 0.43x − 0.27y + 0.19z + 0.31xy` | `−0.8x²` |
| D | Three-factor rotatable central composite with six centers, full quadratic | `5 − 0.125[(x − 0.58)² + (y + 0.58)² + (z − 0.58)²]` | `1.1x³` |
| E | Two-factor rotatable central composite with five centers, full quadratic | `5 − 0.125[(x − 0.75)² + (y + 0.55)²]` | — |

The reference generators supply the geometries. D uses axial distance
`1.681792830507429` and E uses `1.414213562373095` in factorial-step units. The
fixed probes are the center and the all-positive factorial run. Production
`fit_effects_design` fits the raw responses and supplies the fit checks and
fitted stationary coordinates.
The reference interval routine uses the production QR fit's estimate, standard
error, residual standard deviation, and degrees of freedom. The mean interval
targets the true response mean. The single-run prediction interval targets a
new noisy response.

The true maximum is 5 in the interior of each quadratic design's convex hull.
The stationary-point row counts coverage of 5 by the mean interval at the
fitted stationary point. It includes all fitted classifications and locations.
A fit without a unique stationary point counts as a miss.

## Rates

The fit checks use test level 0.05. The mean and prediction intervals use 95%.
Each Wilson 95% interval describes Monte Carlo uncertainty for one row.
Consistency means the interval includes the nominal rate. For the fitted
stationary point, 95% serves as the comparison rate.

The command exited 0 in 78.39 seconds of wall time. Every interval compared with
nominal extends less than 0.65 percentage points from its estimate on either side.

| Design | Measure | Count / campaigns | Rate | Wilson 95% interval | Consistent with nominal |
| --- | --- | ---: | ---: | ---: | --- |
| A | False lack-of-fit call | 288 / 6,000 | 4.80% | 4.29%–5.37% | Yes, 5% |
| A | False curvature call | 305 / 6,000 | 5.08% | 4.56%–5.67% | Yes, 5% |
| A | Lack-of-fit power | 4,491 / 6,000 | 74.85% | 73.74%–75.93% | Descriptive |
| A | Center mean coverage | 5,742 / 6,000 | 95.70% | 95.16%–96.18% | No, above 95% |
| A | Center single-run coverage | 5,717 / 6,000 | 95.28% | 94.72%–95.79% | Yes, 95% |
| A | Factorial mean coverage | 5,721 / 6,000 | 95.35% | 94.79%–95.85% | Yes, 95% |
| A | Factorial single-run coverage | 5,700 / 6,000 | 95.00% | 94.42%–95.52% | Yes, 95% |
| D | False lack-of-fit call | 286 / 6,000 | 4.77% | 4.26%–5.34% | Yes, 5% |
| D | False curvature call | 0 tested of 6,000 | — | — | Unavailable |
| D | Lack-of-fit power | 1,661 / 6,000 | 27.68% | 26.57%–28.83% | Descriptive |
| D | Center mean coverage | 5,685 / 6,000 | 94.75% | 94.16%–95.29% | Yes, 95% |
| D | Center single-run coverage | 5,693 / 6,000 | 94.88% | 94.30%–95.41% | Yes, 95% |
| D | Factorial mean coverage | 5,702 / 6,000 | 95.03% | 94.45%–95.55% | Yes, 95% |
| D | Factorial single-run coverage | 5,738 / 6,000 | 95.63% | 95.09%–96.12% | No, above 95% |
| D | Stationary-point mean coverage of the true maximum | 5,642 / 6,000 | 94.03% | 93.41%–94.60% | No, below 95% |
| E | False lack-of-fit call | 323 / 6,000 | 5.38% | 4.84%–5.98% | Yes, 5% |
| E | False curvature call | 0 tested of 6,000 | — | — | Unavailable |
| E | Center mean coverage | 5,716 / 6,000 | 95.27% | 94.70%–95.78% | Yes, 95% |
| E | Center single-run coverage | 5,689 / 6,000 | 94.82% | 94.23%–95.35% | Yes, 95% |
| E | Factorial mean coverage | 5,710 / 6,000 | 95.17% | 94.59%–95.68% | Yes, 95% |
| E | Factorial single-run coverage | 5,663 / 6,000 | 94.38% | 93.77%–94.94% | No, below 95% |
| E | Stationary-point mean coverage of the true maximum | 5,621 / 6,000 | 93.68% | 93.04%–94.27% | No, below 95% |

The lack-of-fit false-call rates and A's curvature false-call rate agree with 5%.
D and E each returned `curvature_not_applicable` in all 6,000 campaigns because
their axial runs add non-center levels outside the two-level curvature contrast.

A's center mean and D's factorial single-run intervals covered slightly more
often than 95%. E's factorial single-run interval covered slightly less often.
An independent pseudoinverse calculation reproduced all 72,000 fixed-point
coverage decisions. Under the Gaussian model, each fixed-point interval uses
a Student t pivot. The small deviations are consistent with sampling variation
across the 12 marginal coverage comparisons.

The fitted stationary intervals fell 0.97 percentage points short of 95% in D
and 1.32 points short in E. D classified 1,057 fits as maxima, 4,923 as saddles,
and 20 as minima. E classified 2,522 as maxima, 3,229 as saddles, and 249 as
minima. Every quadratic fit gave a unique stationary point. The fitted location
depends on the same responses used for the interval, which changes coverage of
the true maximum.

## Replication with a second seed

The same command with base seed `3307000000` and 6,000 campaigns per design gave
every fixed-point coverage between 94.62% and 95.23%. All twelve Wilson intervals
include 95%, including the three rows above that did not. That supports reading those
three as sampling variation. The stationary-point coverage of the true maximum
replicated its shortfall: 94.15% (5,649 / 6,000) in D and 93.40% (5,604 / 6,000) in E.
False lack-of-fit calls were 4.57% in A, 4.70% in D and 5.42% in E, and A's false
curvature calls were 4.70%.
