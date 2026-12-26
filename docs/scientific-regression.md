# Scientific regression review

`make ci-scientific` runs the fixed scientific profile through current ingestion,
retained preparation, and publishing. It also runs independent scalar, specification,
and unit-conversion goldens. Unexpected scientific differences fail the command.
The check detects changes in behavior. The independent arithmetic and literal
sentinels provide separate correctness evidence. The synthetic inputs do not certify
an analysis method or organism model.

## Run the check

From the repository root, start the disposable compose database and run:

```bash
docker compose -f docker-compose.base.yml -f docker-compose.dev.yml up -d db
make ci-scientific
```

The normal Make defaults supply both guarded test DSNs. To use an isolated test
base, explicitly supply both values:

```bash
export TEST_DATABASE_URL='postgresql+psycopg://fermplot:fermplot@localhost:5532/fermplot_test_science'
export TEST_MIGRATION_DATABASE_URL="$TEST_DATABASE_URL"
make ci-scientific CI_INTEGRATION_WORKERS=4
```

The test-database guard validates the pair before any reset. Do not run two
reset-owning targets against the same base concurrently. Separate invocation tokens
isolate report files, not database resets.

`make ci` and `make ci-integration` run the profile once in ordinary integration and
verify that it completes. The profile has no scale marker. The pull request gate runs
only the tests it selects. It selects this profile for a diff that can change a scientific
result (`scientific_regression_tests` in `scripts/test_sets.py`).

The gate selects the profile if a diff changes a module one of `SCIENTIFIC_ROOTS` imports
directly or through other modules. The roots cover the evaluator, resolver, public read
path, and scientific services that no other root imports. Changes to
`services/scientific_readiness.py` itself also select the profile. So do changes to case
inputs (`SCIENTIFIC_CASE_INPUTS` in `scripts/ci_changed.py`). These inputs include the
corpus loader, the fixtures, this harness, and `backend/sample-data/`.

Every push to main runs the profile. Draft PRs keep the existing no-jobs policy.
`make ci-fast` remains the no-services subset and skips the profile.

`make ci-scientific-versions` (`scripts/check_scientific_versions.py`) runs in every gate.
It fails a pull request that changes a response in an existing baseline while both version
constants match the merge base. Those constants are `EVALUATOR_VERSION` and `RESOLVER_VERSION`.
To compare a response, the check requires the same inputs on both sides. It checks the
case's `sources` section and the response's `spec` for equality. It skips a case or
response with different inputs, as it does a new one.

With equal inputs, the check names `RESOLVER_VERSION` if any resolved input differs
(anything in the response except `result`). If the resolved input matches and the
`result` differs, it names `EVALUATOR_VERSION`. The check skips the `ingestion`,
`catalogue`, and `reads` sections. No label overrides the check. Increase the version it names.

For a partial debugging run:

```bash
make ci-scientific-case SCIENTIFIC_PYTEST_ARGS='-k preview-0001'
```

This runs the independent goldens and selected integration cases but omits the
complete-profile verifier. It is not a passing scientific gate. The ordinary target
requires every declared case, every response and each case's actual, metadata and
diff files; an omitted or skipped case cannot pass.

## Selected profile

The [profile](../backend/tests/fixtures/scientific_regression/profile.json) lists
33 fixture groups and 108 retained response scenarios. Each CSV group imports its
source once before evaluating its related responses. The profile checks artifact
hashes before loading. Generator regeneration tests run separately.

| Case keys | Groups | Responses | Inputs and purpose |
| --- | ---: | ---: | --- |
| `preview-0001`–`preview-0012` | 12 | 42 | All twelve company-preview CSV files: two each for E. coli recombinant, CHO fed-batch, Pichia methanol, yeast ethanol, Bacillus secreted-product and Penicillium penicillin models |
| `quality-1001_clean` | 1 | 5 | Clean v2 control |
| `quality-1002_do_probe_spike` | 1 | 5 | Dissolved-oxygen probe spike |
| `quality-1003_ph_probe_flatline` | 1 | 5 | pH probe flatline |
| `quality-1004_temp_warmup` | 1 | 5 | Temperature warmup |
| `quality-1005_negative_glucose` | 1 | 5 | Negative glucose |
| `quality-1006_range_excursion` | 1 | 5 | Range excursion |
| `edge-contracts` | 1 | 11 | Timestamped CSV and manual assay fixtures: resolved phase/event windows, ties, missing candidates, offset conversion, zero/censored values, projection aliases, absent binding, incompatible units and ambiguous acquisition selection |
| `edge-censoring` | 1 | 2 | Manual assay limits and their Effects eligibility in an experiment with replicates |
| `rate-contracts` | 1 | 2 | Three timestamped CSV observations with independent linear and natural-log rate sentinels, retained relation/basis/fit and public readback |
| `aligned-declared-origin`, `aligned-derived-origin`, `aligned-none-origin` | 3 | 12 | One elapsed-time CSV declared aligned through the public command, once per run origin: every row of the aligned `source_relative` window table and the phase-equals-interval rate |
| `balance-formation`, `balance-scale`, `balance-fed` | 3 | 3 | Formation with measured volume, volume from mass and density, and a declared feed |
| `balance-mass-harvest`, `balance-growth`, `balance-bounded-yield` | 3 | 3 | Mass closure, withdrawal-corrected growth and yield with a censored residual |
| `balance-bounded-specific-rate`, `balance-bounded-mean-specific-rate`, `balance-interior-mean-specific-rate` | 3 | 3 | Fitted and mean per-cell consumption bounds and cancellation of an interior assay |

The balance cases compare the published matrix cell with the stored result.
In the two bounded rate cases, exposure at 0, 24 and 48 hours is 0, 1.5 and 4.5
billion cell-days. Consumption in grams is `0, 5 − m, 5 − f`, where the middle
and final residuals range over `[0, 0.2]` and `[0, 0.1]` grams. One gram per
billion cell-days equals 1000 pg/cell/day.

The fitted slope is `1000 × (10 + 0.5m − 2.5f) / 10.5` pg/cell/day. Its minimum uses the lowest
middle residual and highest final residual. The maximum uses the opposite ends.
The mean for glucose is `1000 × (5 − f) / (4.5 × 180.156)` pmol/cell/day.
Only the final assay contributes to its bounds.

In `balance-interior-mean-specific-rate`, the final volume is 1.2 L and the final
concentration is 1 g/L. The middle assay cancels. The result is a single value
of `1000 × (5 − 1.2) / (4.9 × 180.156)` pmol/cell/day.

`edge-censoring` retains a left-censored first assay with a limit of 1 °C and an
exact Peak of 3 °C. The Effects read fits that Peak alongside three uncensored
replicates and withholds the mean as `censored_response`.

The separate `rate-contracts` group contains two responses from three timestamped
CSV observations at native hours 0, 1 and 3. Product values 1, 2 and 2 give
Sxx=14/3, Sxy=4/3, Syy=2/3: slope 2/7 g/L/h and R²=4/7.
Glucose values 1, 2 and 8 supply a log-linear inverse-hour fit. Independently rounding
150-digit decimal logarithms yields ln2=`0x1.62e42fefa39efp-1` and
ln8=`0x1.0a2b23f3bab73p+1`. For those exact binary64 rationals a and b, slope is
(5b-a)/14 and R² is (5b-a)²/[28(a²+b²-ab)], rounding once to
`0x1.62e42fefa39efp-1` and `0x1.0000000000000p+0`. These are exact sentinels,
not blanket tolerances.

Both fits retain n=3 and actual bounds [0,3]. With one degree of freedom, the standard
errors are √3/7 and |3a-b|√3/14. One rounding gives `0x1.fabfa2e1bc555p-3` and
`0x1.fabfa2e1bc555p-57`, respectively. The residuals at these times are proportional
to (2, -3, 1), so both autocorrelations are -9/14. The fixture creates and reviews only
its own test rate relationships before ingestion and freezes basis,
result relation and fit evidence. Existing 19 source artifacts and result baselines
remain unchanged.

The three `aligned-*` groups ingest `aligned.csv`. It contains product values 0.7, 1, 2,
4, and 5 g/L at hours 0 to 4, with elapsed time only. The groups declare clock alignment with
`PUT /api/data-sources/{id}/clock-alignment`. `aligned-declared-origin` declares the
run origin, `aligned-none-origin` declares none, and `aligned-derived-origin` derives it
by also ingesting the timestamped `aligned-clock.csv`. Each group creates an exponential
phase from hour 1 to hour 3 in elapsed hours. It also creates the same phase in instants
and an instant event at hour 2.

Values 1, 2, and 4 lie on ln y = (t - 1) ln 2. The log-linear `rate:v1` over [1, 3]
is ln2=`0x1.62e42fefa39efp-1`. It has n=3, R²=1, and actual bounds [1, 3]. Under every
origin, the hours phase must reproduce that interval's result, rate evidence, and prepared
input exactly. With a declared origin, the instant phase must do the same. The event then
resolves at hour 2.

With a derived origin or none, the
instant phase and event are `native_time_frame_incompatible`. Every phase and event
window carries the alignment's evidence, its timestamp mapped to the source's lineage.

The six scalar methods are `min:v1`, `max:v1`, `sample_mean:v1`, `last:v1`,
`event_value:v1` and `rate:v1`. Executed coverage includes value, missing, incompatible and ambiguous
outcomes, all/interval/phase/event windows, good-only and good-plus-suspect selection, scaling and offset
conversion. Coverage assertions inspect actual results rather than trusting the
profile's labels. The existing v2 dropout fixture is outside this selected profile.

Company-preview sources use `SOURCE_RELATIVE` time and carry no clock alignment. Their
phase/event requests correctly produce `native_time_frame_incompatible`; they are the
unaligned refusal sentinels.
The timestamped edge fixture supplies successful resolved phase/event coverage.
The preview is a bounded first-site/2 L sample, not the full multi-site corpus.

## What is compared

Expected JSON files live beside the profile, one per group. They record source identities,
ingestion evidence, relevant catalog semantics, and effective response specifications.
They record resolved acquisitions and windows, outcomes and reasons, and values and units.
They also record method and schema versions, scientific times, and selected origins.
Each file contains resolver exclusions, evaluator accounting, and prepared-input digests.

Every field of the retained result, context, observation, plan identity and source-reference models has an explicit
classification as scientific content, mapped identity or execution metadata.
Database identities map through fixture lineage, including source artifact,
segment and row/column origin. Missing or ambiguous mappings fail. Scientific times
and meaningful ordering remain part of the comparison.

Finite values compare exactly using retained binary64 encoding, without a blanket
epsilon. Zero, missing and non-finite markers stay distinct. Build identity,
dependency-lock hash, runtime and implementation digests are report metadata;
changing them alone does not make the science unequal. Relevant catalog changes remain
scientific context. A reviewer must check them even if the scalar value stays the same.

The prepared-input digest covers complete canonical observation records, including
excluded observations and their reasons. Committed baselines store that digest,
not a second copy of every observation.

### Public-read boundaries

The readback checks compare retained results with prepared scientific reads, response
matrix values and preview results. A four-run manual experiment has values 2 and 6,
one blank run, and one uncomputed run. It has four candidates, two eligible runs, and
one exclusion for each missing state. Its mean and median are 4, its minimum is 2,
and its maximum is 6. The high run ranks first and the low run second. A one-row
result limit preserves the denominator.

The check reads the first preview at point budgets of 4 and 2,000. The preview returns
4 and 7 points, respectively. The check verifies that the retained and preview scalars
and durable result counts stay the same.

Admitted response scenarios compare their public representations with retained
results. The wrong-dimensional edge instead asserts the public recompute admission
refusal and its uncomputed matrix cell. The public read never reports a refused request
as a successful publish operation.

The current API for prepared experiments omits window evidence. Its empty window-evidence
projection is an explicit assertion; full evidence remains covered by standalone
retained results and preview reads. Restoring window evidence to that API is a
separate production follow-up, not a baseline update hidden in this test change.

## Read a failure

Each invocation writes into `.scientific-regression/<invocation>/`. Make creates one
immutable exported `SCIENTIFIC_REGRESSION_INVOCATION` token and preserves a supplied
value through child Make invocations. Hosted tokens include run, attempt and job
identity. The harness creates each invocation directory exclusively. The directory pins the profile
hash. `current.json` is a convenience pointer to the latest invocation, not the
identity used by workers or verification.

For the failing case, inspect:

- `<case>.diff.md` shows differing field paths and expected and actual values. For
  binary64 changes it also shows readable decimals and absolute and relative differences.
  It explicitly marks relative change from a zero baseline as undefined.
- `<case>.actual.json`: the collected comparable scientific record.
- `<case>.metadata.json`: execution identity, pass/fail status and stage timings.
- `<case>.inputs.json`: complete actual canonical input evidence when its digest
  changed or no expected baseline exists.

Independent validation failures also preserve inputs. A failure during ingestion,
collection or API readback records its stage and error, plus any scientific records
already collected. Such failures cannot produce a passing or complete candidate.

The report must also include the separate `pipeline-perturbation` proof and diff.
This test changes a real ingestion quality decision while retaining the same maximum
and selected origin. It checks that the harness detects changes in inputs or accounting.
The test collects the control from the same case in the same test without the change.
It does not use the committed expectation as the control. The test therefore writes
the proof even during baseline updates.

The assertion names the case, affected fields and report path. A digest-only
baseline cannot provide old-versus-new observation records; inspect the actual
input artifact and the committed source bytes to trace the change.

When the hosted backend job fails, it uploads this generated report directory,
including hidden files, with 1-day retention. Missing artifacts fail the
upload step. Tracked expectations and candidate files are never accepted as CI
output automatically.

## Review an intended baseline update

First establish why the behavior should change and check the independent goldens.
Generate candidates into a separate ignored directory, preserving an explicit
invocation token for subsequent verification:

```bash
export SCIENTIFIC_REGRESSION_INVOCATION="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
export SCIENTIFIC_REGRESSION_CANDIDATE="$PWD/.scientific-regression-candidates"
make ci-scientific
make ci-scientific-candidate-verify
```

Run the verification command even when the preceding comparison fails as expected.
It reads the existing invocation; it does not rerun pytest or reset a database.
Candidate generation uses the same collector and still fails on mismatches with
committed expectations.

Candidates live in `.scientific-regression-candidates/<invocation>/`.
The verifier requires the exact case and response inventory, completed comparisons, and
successful independent validation. It checks candidate content against that invocation's
actual results. It accepts
a comparison failure caused by baseline drift, but refuses runtime or validation
failures. It does not treat expected scientific drift as approval.

The writer refuses the tracked fixture directory. Inspect the reports, compare
each candidate with its committed case JSON, and copy only reviewed candidate files
into `backend/tests/fixtures/scientific_regression/`. Explain the intended scientific
change in the ordinary PR diff. Before a fresh run, release the explicit token so
Make creates a new invocation directory:

```bash
unset SCIENTIFIC_REGRESSION_INVOCATION SCIENTIFIC_REGRESSION_CANDIDATE
make ci-scientific
```

Then run the required full gate. Do not accept output solely because current code
produced it.

For example, deliberately changing a response's output from g/L to mg/L should
change its unit/specification context and scale the numeric result by 1,000. Review
both changes against the conversion golden and source values before updating that
case's expectation.

By contrast, an upstream quality decision can exclude an additional observation
while leaving the maximum unchanged because another row still supplies it. Changed
exclusions/accounting or the prepared-input digest must fail the check despite the
same scalar. Investigate ingestion and preparation before considering an expected
update.

To add an uncovered behavior, add or reference a small fixed source artifact, pin
its hash, and declare a unique case/response in the profile. Supply a literal or
independently calculated sentinel and an assertion for the behavior actually
executed. Collect a candidate through production ingestion, inspect its evidence,
review the expected JSON, and rerun the complete profile. Keep the existing full
source files intact and avoid a Cartesian product of every option.

## Measured cost

Measurements on 2026-09-12 cover all 19 fixture groups, public reads and the additional
pipeline perturbation test (20 integration tests). The final parent run also passed
195 independent/contract unit tests and verified the complete candidate inventory.
The parent run used six integration workers; the independent implementation run used
four. Both used four unit workers.

| Measurement | Time |
| --- | ---: |
| Parent validation: integration pytest wall time, excluding Make setup | 50.83 s |
| Independent implementation validation: integration pytest wall time, excluding Make setup | 68.82 s |
| Parent run: sum of per-case import times | 118.83 s |
| Parent run: sum of per-case evaluation times | 26.36 s |
| Parent run: sum of per-case public-read times | 31.20 s |

Per-case stage sums overlap across workers and are not wall time. They exclude the
separate perturbation fixture. These samples do not establish a performance threshold
or isolate incremental cost inside the full gate. These local runs provide no timing
for hosted runs.

See [verification commands](verification-commands.md) for gate operations.
