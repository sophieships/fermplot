# Reproducing support decisions on two platforms

Two intentionally ill-conditioned main-effects fits give different equipment verdicts on Linux x86-64 and macOS arm64. In both examples the entire interval lies outside the leverage threshold in exact arithmetic. The difference concerns decisions very close to a boundary. The examples give no estimate of error frequency in normal use.

## Revisions and method

| Revision | Role |
| --- | --- |
| `2837f1d9ca714b1f879e0e366c5d89dc1abc00c9` | Original application |
| `7eedcf87376731f4c8a87a5919588547817ab7cc` | Same application with the independent Lean checker |
| `f3d29667fba3f95466aa705c727fcd30e121771e` | Standalone support correction on the original application |
| `5e7fc1edd72413480ec8db0629362278fc2004d2` | PR #1008 with revised equivalence logic |
| `c14e564dbdcd646721424c745ba1f1ab36ab5767` | Support correction on the measured PR head |

Linux used Python 3.13.12. macOS used Python 3.13.11. Both used NumPy 2.5.5 and SciPy 1.18.1 with one numerical worker. The [comparison script](../../spikes/lean-checker/cloud/challenge.py) has SHA-256 `7cbf5802341e6091d13f3dea1f18f2c80adefa0f7d0f5d977a1d405f837b9674`. Run the [two commands in the index](../../spikes/lean-checker/cloud/CLOUD.md#compare-the-two-boxes) for each candidate.

The exact reference uses the stored model matrix. The box varies in one linear coordinate. The calculation clamps the vertex of the leverage quadratic to the closed interval to compute its minimum. The support limit includes the full relative allowance of 10⁻⁹. The excess is the minimum divided by the limit, minus one.

| Rows | Minimum relative excess at decimal coordinates | Minimum relative excess at rounded endpoints |
| --- | ---: | ---: |
| 128 | 6.567613 × 10⁻⁹ | 6.562199 × 10⁻⁹ |
| 4,096 | 2.253341 × 10⁻⁸ | 2.307982 × 10⁻⁸ |

## Results

The two proposals agreed in every row of this table. Each public entry describes both the center and the tolerance result. The direct interval call bypasses the earlier point and covariance decisions. All interior controls passed.

| Platform and rows | Original named result | Original public result | Original direct interval pass | Corrected named result | Corrected public result | Corrected direct interval pass |
| --- | --- | --- | --- | --- | --- | --- |
| Linux 128 | untested | pass | yes | hidden extrapolation | violation | no |
| Linux 4,096 | untested | pass | yes | hidden extrapolation | violation | no |
| macOS 128 | hidden extrapolation | violation | no | hidden extrapolation | violation | no |
| macOS 4,096 | untested | unresolved | no | hidden extrapolation | unresolved | no |

The covariance check on macOS withheld the 4,096-row decision as `covariance_unresolved` before testing the point. The corresponding bound on Linux was about 4.57 × 10⁻⁹. A missing covariance certificate cannot provide a pass. A small covariance bound alone cannot settle the point comparison because it excludes errors in the fitted maximum and query arithmetic.

The candidate compares integer quadratic forms on stored model rows. For a box it also requires a sufficient upper bound. A failed upper bound alone leaves support undecided. The equipment procedure can find a violating point or subdivide. The code still needs cost measurements on wide models and whole searches, exact rank review and a review of any additional model-version changes.

## Unit regressions

From the root of each candidate checkout, after `make backend-env`, run the selected Effects unit files.

```sh
files=$(cd backend && find tests -maxdepth 1 -name 'test_study_effects*.py' ! -name '*_api.py' | sort | tr '\n' ' ')
make test-unit CI_UNIT_WORKERS=1 TEST_PATHS="$files --tb=short"
```

The standalone correction passed 585 tests on Linux. The combined variant passed 604 on Linux and 604 on macOS. Each run reported two dependency deprecation warnings. The numbers overlap and must not be added. The Linux runs used fresh clones of the published branches. The macOS run used the tree that became the combined commit. The retained-read comparison preserved every field under its existing tolerances apart from the two model version values and the resulting input digest. These runs exclude integration and performance tests.

## Independent checks on the baseline

Use the [checker instructions](../../spikes/lean-checker/README.md) at the pinned checker revision. The core and Mathlib replay used Lean 4.37.1 with Mathlib at `58f6e1abecd1dd1ec62c854c5c1d0aa266502bcf`. The audit covered 92 core modules and 20 extension modules, with 3,785 and 363 theorem declarations including private and generated declarations. It refused none. Only propext, Classical.choice and Quot.sound were reached.

- The inverse certificates for each of the two boxes established the outside result for every row of both the exact decimal and the rounded model intervals. Four disputed fitted rows were within the threshold and five outside points were beyond it.
- Seven guarded integration tests produced 47 synthetic API captures. Native and interpreted results agreed for 91 packets including 44 controls or alterations. Of 20 application passes, 15 were independently verified, three were limited to grouped calculations, and two were withheld. Among 18 exhausted searches, 15 received independent certificates. All nine violations were withheld.
- Matrix replays checked 1,688 fit answers, 711 covariance answers, 2,438 planner answers and 2,379 support packets including 19 malformed inputs. The planner preview checks verified 35 bounded certificates from 27 previews and rejected 105 increases by one binary64 step above the method's ratio.
- Ranking replay covered 255 fitted searches, a capped 4,096-setting scan, 300 synthetic searches, 21 altered controls and four mutated searches. The ranking theorem assumes the supplied scores and point and box outcomes.
- A separate blocked-decimal example reported zero residual sum of squares and positive pure error. Check the response representation and nested model spaces before interpreting this discrepancy. Neither support branch changes the pure-error calculation.

The Lean statements concern the supplied numerical inputs, certificates and model hypotheses. Capture identity, transport, the complete application and the candidate Python implementations remain outside these proofs.
