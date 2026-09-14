# Scientific regression CI: implementation plan

Status: implemented, 2026-09-12. The fixed 19-group, 83-response profile, public-read
checks, drift reports, candidate verification and CI routing are complete. Independent
local runs passed the profile and the real pipeline perturbation proof. No production
behavior changes are included. The operating guide records measured focused-run cost.

Operating instructions and the selected-case inventory:
[`scientific-regression.md`](scientific-regression.md).

## Objective and acceptance criteria

On every ordinary CI run, re-analyze a fixed, representative selection of synthetic
inputs with the current implementation and compare the scientific output with a
checked-in baseline. Retain the existing independent calculation goldens. An
unexpected change must fail CI with enough evidence to identify the affected input,
response and field without reconstructing the run manually.

The completed work must demonstrate all of the following:

- Real CSV bytes pass through production ingestion, input resolution, unit handling,
  scalar calculation, retained publication and scientific reads.
- The profile covers all five scalar methods and all four outcome categories, plus
  quality filtering, physical windows, unit conversion and source identity.
- A changed value, exclusion, selected origin or outcome causes a useful failure,
  including when the final scalar happens to remain unchanged.
- Identical inputs and code produce identical comparable results in separate fresh
  databases, despite different execution IDs and storage locations.
- Missing cases, failed ingestion, skipped required scenarios and absent reports
  cannot be mistaken for a passing comparison.
- Expected-output updates are explicit ordinary code-review changes. CI never
  accepts its own newly generated output as the baseline.

This work implements CI change detection. Deployment-triggered recomputation,
user-facing result history/diffs, archival policy and changes to implementation
versioning belong to the subsequent product work. Existing historical replay
continues to serve its current purpose.

## Architecture decisions

### 1. Use pytest and the existing PostgreSQL isolation

Build a small test-support module and data-driven integration tests under
`backend/tests/`. Use `guarded_database`, the migrated test template, existing
temporary upload storage and ordinary workspace ownership. Do not add a parallel
test database manager or a production regression service.

The current fixtures recreate database/upload state before each integration case.
Make a corpus run, or a small explicitly related fixture group, the unit of pytest
parametrization. Load it once and evaluate all its response scenarios within that
case. This avoids one database rebuild and CSV import per scalar while retaining
isolation and useful per-run failures. Avoid a session-wide loaded corpus, which
would conflict with the current reset lifecycle.

### 2. Freeze input bytes; execute current production code

Reference the checked-in 12-run company preview and existing v2 quality fixtures.
Verify their hashes before loading. Keep the generator's existing regeneration
tests separate: changing a simulator should not silently change the inputs and
expected analysis in the same test invocation.

Use the current seeded catalogue and pin the relevant semantic catalogue snapshot
in the regression baseline: metric code/version/qualifiers, unit identities and
conversion ratios/offsets, relevant quality rules and approval configuration.
Declare fixture-only catalogue approvals explicitly. Do not broadly mark everything
approved or overwrite changed seed definitions to make a baseline pass. Catalogue
changes should appear as changes to scientific context as well as any resulting
output changes. This detects seed and migration effects without snapshotting
unrelated catalogue labels and administrative metadata.

The loader currently derives its timeline from the load ledger. Give test loads a
fixed clock at that boundary and preserve actual scientific timestamps and offsets
in comparisons. Do not normalize away meaningful time changes.

### 3. Call the scientific services and verify public reads

Use the real `load_corpus` / `IngestionPipeline` path and retained preparation and
publication services. Reuse small existing test helpers for actor, quota and attempt
guard setup where they fit. The current `scalar_fixture` inserts measurements and
writes a placeholder source file; it must not become the corpus ingestion fixture.

For v2 files without a company manifest, use a thin test adapter that creates the
normal source/upload records and invokes production ingestion. It must not parse,
normalize or calculate observations itself. Existing tiny manual-assay and
ambiguity fixtures may supply cases that the CSV corpus cannot express.

Invoke scientific computation synchronously at the service boundary, then read the
published result through existing APIs. Existing job/containment suites already
exercise process scheduling, cancellation and deadlines. Starting a real worker
for every regression response would add runtime and failure modes without adding
numerical coverage to those same calculations.

### 4. Compare a typed scientific record, with exhaustive field treatment

Use a small closed, test-owned record assembled from existing typed result and
retained-input models. Treat every source field explicitly as either scientific
content, a mapped identity, or execution metadata. Check this classification when
the source models change so new scientific fields cannot disappear silently.

Compare:

- Effective response specifications and relevant catalogue semantics.
- Outcome, reason, value, unit identity, method and meaningful method/schema versions.
- Resolved acquisition/window, scientific times, selected candidate time/distance,
  tie counts and reported selected origins.
- Resolver exclusions, evaluator accounting and scientific warnings.
- Source-file identities and a digest of the complete canonically ordered prepared
  observation records, including excluded observations and their reasons. The digest
  covers consumed input evidence beyond the bounded origin sample in a scalar result.
- Published/read representations and the selected study summary outputs.

Map database UUIDs to fixture identities using actual lineage: corpus run key,
source artifact identity, source segment, row/column origin, and explicit IDs for
manual fixtures. Require unique mappings and fail on missing lineage. Never map an
observation by its value, timestamp alone or position in the returned result.
Sort only collections whose contract is unordered; preserve scientifically
meaningful ordering.

Record build SHA, dependency/runtime identity and resolver/evaluator source digests
as execution metadata in reports. Do not make their equality a condition for
scientific equivalence: their changing is precisely why this check is running.
Preserve method/schema versions as scientific context.

Compare finite scalar values exactly, using the existing retained binary64 encoding
where applicable. Show readable decimals and absolute/relative deltas in reports;
do not add a blanket epsilon that conceals drift. Missing and non-finite input
markers remain explicit. A future genuinely approximate method can define its own
reviewed comparison rule when introduced.

### 5. Keep baselines small and reports useful

Store JSON expectations per corpus run or small edge-case group under
`backend/tests/fixtures/scientific_regression/`. Keep source bytes in their existing
sample-data locations. Expected records contain structured scalar/context results
and prepared-input digests, not a second checked-in copy of every observation.

Write actual results, metadata and a Markdown difference report into an ignored
output directory. On a prepared-input digest change, include the actual canonical
input records as an artifact so the changed path can be inspected. Do not promise
an old-versus-new diff of every observation from a hash-only baseline; the committed
per-response fields provide the direct old/new comparison.

## Commit sequence

### Commit 1 — `test(science): define regression cases`

**Changes**

- Add a closed profile describing fixture paths/hashes, stable case keys, explicit
  response specifications and expected coverage categories.
- Add the comparable-record model and identity/field-classification rules.
- Start with one preview run and a small hand-verifiable response. Introduce the
  remaining profile entries together with their executable cases in commit 3.
- Reference the existing calculation goldens; do not copy their expected answers
  into a second evaluator implementation.

**Justification**

The comparison contract is the foundation. Defining scientific identity and the
allowed normalization first avoids both unstable UUID snapshots and comparisons
that accidentally remove real differences.

**Evidence**

Focused tests reject duplicate case keys, missing fixture files/hash mismatches,
ambiguous origin mappings and unclassified result fields. Verify one comparable
record preserves the distinction between zero, missing and incompatible results.

### Commit 2 — `test(science): add corpus result baseline`

**Changes**

- Add a fixture that loads the first run through production ingestion in a guarded
  database, with real retained source files and explicit test catalogue approval.
- Evaluate its responses with real retained preparation/publication, collect the
  comparable record and compare it to a checked-in expected file.
- Include the relevant catalogue snapshot, stage counts, source identity and
  prepared-input digest from the start.
- Fail on ingestion errors, missing required responses and unexpected extra results.

**Justification**

This is the first complete vertical slice. It proves that the chosen boundaries
actually detect upstream preparation changes before the profile grows. The runner
must consume application output, never recompute expectations during comparison.

**Evidence**

Independently check the initial hand-verifiable scalar from the fixed source data.
Run the case twice in fresh databases and compare actual scientific records.
Inspect the retained source linkage and published result. Demonstrate that changing
an expected scalar fails the test with the case key and differing field.

### Commit 3 — `test(science): cover representative corpus`

**Changes**

- Expand to all 12 preview runs, covering all six organism models.
- Add the five existing v2 pathology cases and a clean control, selecting response
  scenarios that exercise their quality behavior.
- Add only the small explicit edge fixtures needed for contracts not represented by
  those files: ambiguous selection, absent binding, incompatible units, and manual
  assay/projection behavior. Reuse existing fixture patterns and literal oracles.
- Cover min/max/mean/last/event value, all/interval/phase/event windows, good-only and
  good-plus-suspect selection, unit scaling and offset conversion, and all four
  outcome categories. Use targeted combinations rather than a Cartesian product.
- Add a coverage assertion tying declared categories to executed case results. An
  entirely missing corpus response set must not satisfy the profile.

**Justification**

Organism diversity supplies realistic shapes, densities and phase structure;
adversarial fixtures supply semantic coverage. Neither is a substitute for the
other. The first-site/2 L preview is a bounded CI sample, not a claim to validate
every full-corpus site and scale combination.

**Evidence**

Run the expanded profile and existing scalar/unit goldens. Check designated
sentinels against independent arithmetic or literal expectations, including
conversion and missing/ambiguous outcomes. Measure import and evaluation time
separately. Do not accept the initial baseline solely because current code emitted it.

### Commit 4 — `test(science): check published result parity`

**Changes**

- Read the corpus's published values through existing prepared scientific queries
  and response-matrix APIs and compare their science to the same retained baseline.
- Add one small study/cohort with explicit membership and summary expectations to
  cover eligibility counts, exclusions and a representative aggregate/ranking case.
- Verify selected preview results agree with retained results and that changing a
  display point budget leaves scalar results unchanged.
- Reuse existing frontend/export golden tests for exact rendering; do not create a
  screenshot baseline or run browser rendering for every corpus response.

**Justification**

A correct evaluator does not guarantee that the user receives the correct result.
These checks cover selection and presentation boundaries while keeping one source
of scalar expectations. Summary expectations remain explicit because aggregation
is additional scientific behavior.

**Evidence**

Compare value, unit, outcome/reason, relevant warnings and provenance across stored
and API records. Assert the exact cohort membership/denominator and small summary
oracle. Confirm preview execution does not change the durable result under test.

### Commit 5 — `test(science): report scientific drift`

**Changes**

- Emit structured actual results and a Markdown report grouped by input/context,
  outcome, numeric value, selection/provenance and accounting changes.
- Include old/new values and absolute/relative deltas, with an explicit zero-baseline
  representation where a relative delta is undefined.
- Use separate per-case output files so xdist workers do not append to shared files.
- Add candidate-baseline generation that writes to a separate output path. It uses
  the same collector and never overwrites committed expectations automatically.
- Add focused detection tests: changed scalar, same scalar with different origin or
  exclusion, changed relevant unit context, missing/extra response, and incidental
  UUID/build metadata changes that leave science identical.

**Justification**

The practical product of a failing test is the explanation it leaves behind. A
reviewable candidate artifact lets a normal PR explain an intended change without
adding behavior-classification forms, approval chains or an automatic rebaseline.

**Evidence**

Verify each meaningful perturbation fails with the exact field and case identified.
Use one bounded pipeline perturbation to prove a real changed observation or quality
decision reaches the detector. Check incidental identity changes pass without
discarding lineage. Review a deliberately failing report for readability and verify
candidate generation leaves tracked baselines untouched.

### Commit 6 — `ci(science): gate runs on corpus results`

**Changes**

- Include the corpus profile in ordinary `ci-integration`, alongside existing backend
  coverage. It is not scale-marked and runs once in the full gate.
- Add a focused `make ci-scientific` target for the profile plus the small independent
  scalar/unit golden selection, using the existing environment and test-DB guards.
- Make scientific validation required on every ordinary hosted CI run, including
  frontend-only changes: reuse the backend job's full integration run when selected;
  otherwise run the focused scientific target in a conditional lightweight job.
  Update local `ci-changed` equivalently. Do not run the corpus twice for backend PRs.
- Upload actual results and difference reports even on comparison failure, with
  bounded retention. Require the profile's complete case/result inventory; a missing
  result or unexpected skip fails the scientific check.
- Preserve `ci-fast` as the documented no-services subset. It is not evidence that
  the full scientific check ran.

**Justification**

This makes the user's every-CI-run requirement explicit without making frontend-only
work run every backend integration/containment test. Reusing existing integration
execution on backend changes avoids duplicated corpus cost and competing resets of
the same test database. The focused fallback owns the usual guarded resources for
its own job; do not run two reset-owning commands concurrently against the same base.

**Evidence**

Exercise classifier cases for backend, frontend, shared fixtures, dependencies and
documentation-only diffs. Verify each ordinary CI path includes exactly one corpus
execution and the golden checks. Verify failure artifacts survive a forced mismatch
and a missing required scenario produces a failed check. Measure incremental wall
time on the local reference host and hosted runner when available; record results
without inventing a pass/fail timing threshold from one sample.

### Commit 7 — `docs(science): explain regression review`

**Changes**

- Document the profile, baseline fields, exact comparison rule and focused command.
- Document reading a failure report, generating a candidate, reviewing changed
  expectations and adding a fixture for an uncovered behavior.
- Record the selected-case inventory and measured cost. Link from `docs/README.md`
  and the existing verification documentation.
- Include one example of an intended change and one example of an upstream
  regression that left a scalar unchanged but changed its evidence.

The selected implementation uses 12 company-preview files, the clean v2 control
and five pathology files (1001–1006), and one timestamped/manual edge group. The
v2 dropout fixture is not selected. Company sources retain their source-relative
time frame: phase/event requests there assert the native-frame refusal, while the
timestamped edge group covers successfully resolved phase/event windows.

Public-read parity preserves current API boundaries: wrong-dimensional recompute
asserts admission refusal and an uncomputed cell; admitted cases compare published
science. The response refresh/history implementation restores the prepared-study
window evidence. Its reviewed baseline change adds 27 public-read evidence fields
across two fixtures without changing scalar values or prepared-input expectations;
standalone and preview results continue to retain complete evidence.

**Justification**

Short operational instructions make the harness maintainable. The normal PR diff
remains the place to explain and review changed scientific behavior; a separate
communication process is unnecessary.

**Evidence**

Follow the documented focused workflow once, including inspecting an intentional
failure and restoring the unchanged expected fixture. Run `make ci-changed` during
iteration and one final `make ci` before the final push. Run `make ci-scale` too if
implementation touches ingestion, corpus-loading, reset or measurement-lineage
production paths; this test-only plan does not require changing those paths.

## Delivery boundaries and risks

Keep these commits in one draft PR so intermediate tooling and partial coverage are
reviewable together. Each commit should leave its introduced tests passing. Mark
the PR ready only after the complete gate passes, following the existing repository
workflow.

The first measurements may show corpus ingestion dominating CI time. Investigate
setup repetition and case grouping first. Preserve complete source files and
scientific coverage; do not truncate time series or silently move the check to the
scale lane. Report unrelated production performance findings separately rather
than expanding this change into an optimization project.

The baseline detects behavior change, including changes to existing bugs. Independent
goldens and explicit initial sentinel review provide correctness evidence; synthetic
simulation truth is not a certification of the analysis or biological model.

An existing acceptance-runner reference to the removed
`comparison-view.test.tsx` file is a separate maintenance follow-up. It does not
need to be fixed to implement this harness through the ordinary CI lanes.
