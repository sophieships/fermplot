# Independent numerical verification

This research checker verifies numerical claims made by a fixed version of the application. The application does not import it. The checker accepts an untrusted certificate only after recomputing its conditions. A failed certificate can leave the question open.

## Reproduce

Use Lean 4.37.1 from the toolchain file here. The core uses Lean's bundled libraries and Python 3.12 or newer. For application comparisons, install the locked backend environment from the repository root with `make backend-env`. Run the following from this directory with one build worker.

```sh
make -j1 proofs native
make -j1 replay-matrices replay-witnesses
make -j1 replay-grid check-support
make -j1 oracles
```

Run these targets against the application in this checkout. For the [candidate comparison](cloud/CLOUD.md), use a separate application checkout. The fixed outside examples have the same exact answer on Linux and macOS. The baseline can accept, reject or withhold a setting depending on the numerical library. The checks record its actual leverage comparison and covariance decision separately from the exact result. The interval tests require the exact calculation to reject every disputed box and distinguish the nearby inside and crossing controls.

`proofs` compiles every top-level Lean module with warnings as errors, asks `leanchecker` to replay its declarations, runs negative controls on the proof auditor and checks the axiom dependencies of the compiled modules. The auditor permits only `propext`, `Classical.choice` and `Quot.sound`. It checks imports in batches to limit memory. The Student table also has two Python checks based on rational enclosures. Run in a fresh source tree when switching branches to avoid old compiled modules.

The optional analysis layer uses Mathlib v4.37.1, commit `58f6e1abecd1dd1ec62c854c5c1d0aa266502bcf`. Set `MATHLIB_DIR` to the absolute path of a separate checkout. To prepare a new one, use an empty location and fetch only the required module caches.

```sh
git clone --depth 1 --branch v4.37.1 https://github.com/leanprover-community/mathlib4.git "$MATHLIB_DIR"
imports=$(awk '/^import Mathlib\./ {print $2}' mathlib/*.lean | sort -u)
(cd "$MATHLIB_DIR" && lake exe cache get $imports)
make -j1 replay-planner MATHLIB_DIR="$MATHLIB_DIR"
```

Use a POSIX shell for these commands. The planner target includes `mathlib-check`, kernel replay of the real-analysis theorems and the planner proofs, and differential checks on actual preview objects. With the backend and Mathlib ready, `make -j1 verify MATHLIB_DIR="$MATHLIB_DIR"` runs the local numerical gates without database captures.

For the API comparison, use a Git checkout, Bun, uv and the repository's test PostgreSQL service. Supply a **new directory** outside the repository and keep its parent available until the run ends. The script exports committed HEAD to a disposable tree, installs the two test helpers there, and uses the project's guarded, per-checkout integration target. It clears inherited test URLs. Use only synthetic fixtures. Each test reads the retained input and the response in the same exported database snapshot.

```sh
make -j1 capture CAPTURES="$CAPTURES"
make -j1 verify-captures CAPTURES="$CAPTURES"
```

`replay-live` compares the native and interpreted verdict and exit code for each trusted capture and for altered inputs. `verify-captures` adds a decimal coding investigation. A capture and its digest stored together are useful regression evidence. For an independently supplied file, pin its digest at capture time and use `python3 bridge.py FILE PINNED_DIGEST`. Treat the directory as private.

## What a successful verdict proves

[RealVerdict](mathlib/RealVerdict.lean) proves the result for the pure function that produces the printed label and exit code. The profile is a raw, full quadratic with three numeric axes, one active response and a single one-sided limit. It admits 11–30 fitted units. [RealFit](mathlib/RealFit.lean) defines the real least-squares quantities in natural coordinates. [StudentTable](mathlib/StudentTable.lean) proves uniqueness of the 95th percentile of the normalized Student t integral in each table interval of width 10⁻¹⁷, for 1–20 residual degrees of freedom.

For each admitted independent run, the fit uses the parsed response and planned levels. At every real point of the closed tolerance box, each coordinate lies between observed extrema and leverage is at most the maximum training leverage. With residual deviation s, prediction p, leverage h and the same critical value q everywhere, an upper limit requires p + q·s·√(1+h) strictly below the limit. A lower limit uses the opposite inequality with subtraction. These are statements about the fitted model. The proof does not establish independence of the observations, future outcomes or simultaneous statistical coverage.

| Exit | Interpretation |
| --- | --- |
| 0 or 5 | The API reported pass and the checker verified its own stricter calculation. Code 5 flags a training leverage of one. |
| 4 or 6 | The API exhausted its search budget. An independent proof succeeded. Code 6 flags a training leverage of one. |
| 3 | Calculation on batch means only. Group membership is declared by the input. |
| 2 | The checker withheld a claim. Inspect the printed reason. |
| 1 | The checker rejected the packet or the process failed. Inspect output and stderr. |

The trusted boundary includes the database snapshot, input projection, JSON translation, request identity, display formatting and runtime I/O. Lean checks the supplied tokens, row membership, coding, means and agreement at the displayed center precision. It recomputes the fit. It does not prove the application computed every intermediate number correctly.

Its exact support threshold is stricter than the application's documented relative slack of 10⁻⁹. The summed-squares and subdivision searches in Python only propose certificates. A search that fails to find one establishes no impossibility.

## Additional checks

- [RowBoxMain](RowBoxMain.lean) checks an integer inverse witness and proves whole-row-box decisions. `within` and `beyond` each quantify over every row of the supplied intervals. `unresolved` gives no conclusion. [CornerMaximum](CornerMaximum.lean) proves the vertex criterion. The bounded Python search in [box_support](box_support.py) is independently tested. For derived features, a corner of a product of row intervals can be unreachable by any physical setting.
- [StableSupport](StableSupport.lean) uses a certified covariance error and can abstain near the threshold. [RowOrder](RowOrder.lean) proves invariance for a fixed factor and agreement of decisive answers under valid recertification. [FitBounds](FitBounds.lean) and [FitClearance](FitClearance.lean) bound coefficient and residual error and derive a sufficient strict limit test.
- [NestedRSS](NestedRSS.lean), [Press](Press.lean), [WidthFloor](WidthFloor.lean) and [Reparameterize](Reparameterize.lean) cover nested least squares, deletion diagnostics, a minimum width and changes of feature basis.
- [GridReplay](GridReplay.lean) checks published rankings against the recorded scores and outcomes. [GridRegret](GridRegret.lean) quantifies how score uncertainty affects the best choice. The ranking proof takes the point and box outcomes as hypotheses.
- [Planner replay](replay_preview.py) ties D, I and target bounds to the same returned proposal. D uses literal kernel proofs. I and target bounds use the compiled verifier with a proved acceptance rule. Rejection after raising a bound one floating-point step tests the certificate method's ratio. The true optimum may admit a tighter bound.

The experimental reproducers characterize this application revision. Their numerical examples can depend on the platform's QR and BLAS implementations. A reproducible mismatch on a constructed case does not measure the rate of errors in ordinary use.
