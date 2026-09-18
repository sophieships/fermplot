# Metric presets, scientist definitions, and calibration

Planning date: 2026-09-13. Status: proposed implementation plan; no application,
schema, catalogue, or calibration changes have been implemented by this document.

The owner’s direction is to provide thoroughly checked global metric identities
and presets, let scientists customize or add definitions, and retain the complete
definition history and the differences between edits. Calibration must be part of
the scientific evidence used to interpret observations and reproduce results.
The ownership, schema, API, and sequencing choices below are implementation
recommendations. They do not amend locked contracts by themselves.

## 1. High-level structure

| Workstream | Outcome | First complete acceptance example |
| --- | --- | --- |
| A. Definition foundations | Complete immutable revisions, global presets, workspace customizations, scoped resolution and calculation admission | A scientist customizes a global metric, uses it in their workspace, and inspects its history |
| B. Scientific context and presets | Explicit input requirements, applicability limits, reviewed methods and reference examples | A DO preset explains its reference convention and identifies missing conversion inputs |
| C. Calibration and application | Versioned evidence, bounded calibration calculations, explicit observation bindings and reprocessing | An assay curve is revised and applied to selected samples without double dilution correction |
| D. Results and scientist workflows | Usable editors, impact previews, refresh, historical comparisons and preserved completed results | A calibration change yields a new result with an inspectable explanation and the old result intact |
| E. Synthetic verification and release | DO and assay examples in the recovered corpus, independent checks, populated migration and capacity evidence | Both examples work through the real local application and its retained history |

Deliver A as a useful metric-authoring slice. Deliver B–D as a complete calibration
slice. Integrate E throughout rather than leaving all application verification to
the end. The 180-run, nine-study corpus remains the showcase target; its unfinished
organism models are a separate workstream. This document details the metric and
calibration work and its integration points with that corpus, not a replacement
commit plan for all six organism models.

## 2. Current evidence and constraints

Inspected local main: `d0d08097`, including response refresh/history from PR #802
and the scientific regression lane from PR #801. The recovered corpus branch is
`feat/alpha-designed-corpus`; its preserved dirty simulator work must be reconciled
with current main before integration. Recovery files and private handoffs stay out
of repository commits.

- `MeasurementType` has a global unique code and mutable current definition;
  `MetricRevision` stores snapshots before edits. The shared snapshot helper omits
  `method`, `basis`, `wavelength`, and `assay_type`. Existing incomplete historical
  snapshots cannot be made complete by copying today's values into them.
- Metric resolution currently loads active global definitions. Scoped authoring
  needs changes in discovery, mapping, selected-ID lookup, chart classification,
  comparison, assays, imports, catalogue snapshots, and background jobs.
- `scientific_catalog_fingerprint` serializes the whole metric/unit catalogue.
  Private edits must not enter another workspace's fingerprint or invalidate its
  observations and jobs.
- Calculation admission uses a global active pilot catalogue registration.
  Scientist-authoring is incomplete if a platform operator must manually replace
  that registration after every workspace edit.
- Assays retain preparation and dilution metadata, but there is no first-class
  calibration record, binding, standard-curve workflow, or retained application
  evidence in the inspected metric/assay paths.
- Raw, normalized, and curated measurements, correction replay, source retention,
  scientific unit evidence, response jobs, and immutable result history already
  exist. Extend those paths rather than introducing another calculation or
  measurement-correction system.

The applicable locked contracts include [metric identity](contracts/metric-identity.md),
[workspace ownership](contracts/workspace-ownership.md),
[measurement read/write](contracts/measurement-rw.md),
[source interpretation](contracts/source-interpretation.md),
[scientific unit evidence](contracts/scientific-unit-evidence.md),
[scientific specifications](contracts/scientific-specifications.md),
[retained inputs](contracts/retained-scientific-inputs.md), and
[response jobs](contracts/scientific-response-jobs.md).

## 3. Product and scientific rules

### 3.1 Global presets and workspace definitions

Use the existing metric identity and revision model as the foundation. A global
preset is a global definition with reviewed requirements, methods, references,
and validation evidence. It is directly usable; workspaces need not copy every
global metric just to use it.

Editing a global preset creates a workspace-owned customization linked to its
exact parent metric revision. Editing a workspace definition appends a revision.
Creating from scratch creates a workspace identity with no global parent.
Scientists and workspace admins can perform these actions. Technicians can bind
existing eligible definitions during mapping and supply acquisition/sample
context; viewers can inspect visible definitions and history. Calibration authorship
and application are scientist actions. Global catalogue changes remain platform
administration actions.

Preserve existing global UUIDs and codes. Keep the current globally unique machine
code invariant initially, using opaque unique codes for new private identities;
commands and saved scientific references use UUIDs. Display names and aliases may
overlap across scopes. A matching name never silently replaces a global metric with
a customization. An explicit mapping wins; otherwise multiple visible candidates
remain ambiguous and the scientist or technician chooses.

A customization remembers its parent revision but does not dynamically inherit
future edits. Offer a comparison between the old parent, the updated global preset,
and the workspace definition. Adopting an update creates another local revision;
conflicting edits require an explicit choice. Retirement preserves all references.

### 3.2 Definition contents and valid inputs

Each definition revision contains:

- Quantity/analyte, scientific meaning, source representation, reporting basis,
  method and relevant qualifiers, output unit or explicit dimensionless identity.
- Typed input requirements: input name, dimension/unit, required conditions,
  allowed source scope, supported values/range, and treatment of missing values.
- Applicable named calculation/calibration models and their versions, parameters,
  supported domain, correction order, and independently checked examples.
- References and the scope of validation: reviewed global, scientist-authored,
  externally reported, or synthetic provenance, without implying equivalence.
- Change reason, authorship, parent revision and a complete effective snapshot.

Inputs can be constants, explicit sample values, or referenced contextual
observations. Store the values at their actual scope: instrument/acquisition,
assay batch, sample, or observation. A definition describes how a temperature
input is used; a run records the actual temperature evidence.

Make requirements conditional on the requested operation. Reading a reported
DO percentage does not require reconstructing a proprietary sensor signal.
Converting that percentage to concentration may require additional reference and
medium information. Missing information blocks the dependent transformation with
a specific reason, while preserving the original reported data for inspection.

Use a typed, bounded input schema with documented dependencies, not unrestricted
expressions in validation rules. Scientists can create definitions, select supported
models, and supply their parameters. A scientifically new executable model requires
a versioned implementation and reference tests; arbitrary uploaded Python or
JavaScript is outside this slice. Unsupported methods can still describe imported
reported values, with their limits made explicit.

### 3.3 Identity, revision and change effects

| Change | Behavior |
| --- | --- |
| Name, explanation or citation | Save a revision and diff; no observation rewrite or numerical recalibration |
| Scientific requirement, model parameter or applicability rule | Save a revision; show affected bindings; applying it to existing data is explicit |
| Different quantity or incompatible reporting basis | Create a linked successor/custom metric identity; do not pool observations by matching name or dimension |
| New calibration performed | Save a calibration record and bind its applicable interval/batch; no automatic historical correction |
| Error corrected in an old calibration | Save a new calibration revision; preview and explicitly apply to selected historical observations |
| Revert | Create a new revision restoring the chosen content; retain the intervening history |

Maintain separate full-definition and scientific-content digests so a spelling
change is not mistaken for a numerical dependency change. A same-value scientific
change remains visible in evidence comparisons. The active identity points to a
saved revision; every saved revision has a complete immutable snapshot and a
structured parent-to-child diff. Snapshot and diff are written atomically.

For legacy history, retain original snapshots exactly. Capture the current known
definition at adoption with a truthful capture origin. Do not fabricate missing
past fields, calibrations, timestamps or uncertainty. Historical serializers must
preserve original absence and canonical bytes.

Changing units is not always a mathematical conversion: sample basis, chemical
identity, assay method and calibration validity must also permit comparison.
Cross-definition pooling requires an explicit supported equivalence/conversion
decision. Uncertainty alone does not prove equivalence.

### 3.4 Scoped scientific admission

Extend the existing catalogue validator and immutable registration machinery with
workspace-scoped registrations and active control. A registration freezes the
definitions, unit evidence, supported method identities and input requirements
needed for that workspace. Global units and reusable method implementations remain
shared. Authoring and activating a valid workspace revision should produce the
necessary local registration through the server in the same coherent command;
there is no extra platform-operator step for ordinary scientist edits.

Saving incomplete work is permitted as a non-active draft; activation checks
structural and computational readiness. The scientist can be the author and the
person accepting the assumptions. No external reviewer or second-person approval
is required. Activation is not a claim of universal scientific validation.

New fingerprints include only the visible, consumed scientific definitions and
unit/conversion evidence. Catalogue concurrency fences distinguish shared global
changes from private workspace changes. Preserve historical global registrations
and old evidence formats; explicitly scoped new admission does not relabel old
executions. Define one lock order across registration, source/run, catalogue and
audit operations before implementing the commands.

An edit in workspace A must not reveal metadata in workspace B, stale B's results,
or block B's unrelated publication. An in-flight job that consumed an edited
definition in A must not publish under the wrong revision. Metadata-only edits
must not invalidate usable scientific unit evidence just because the full snapshot
changed.

## 4. Calibration design

### 4.1 Records and ownership

Use workspace-owned calibration identities with immutable revisions. Each record
identifies the instrument/sensor/channel or assay method/batch to which it applies.
Begin with typed scoped identifiers; a general instrument asset-management product
is unnecessary. Retain the following when applicable:

| Field group | Required evidence |
| --- | --- |
| Identity | Calibration ID/revision, workspace, instrument/channel or assay batch, compatible metric/model revisions |
| Reference observations | Reference values and units, measured responses, standards/lots, blanks, replicates, excluded points and reasons |
| Model | Equation/model ID and implementation version, coefficients, fitting direction, weighting, covariance or stated uncertainty information |
| Conditions | Calibration temperature, pressure, humidity, medium/matrix, preparation and method-specific inputs |
| Applicability | Signal and output ranges, effective interval or batch, limits, and explicit permitted extrapolation policy |
| Time and authorship | Performed time, entered time, effective time, author, revision reason and review decision |
| Original evidence | Original files/certificates, immutable hashes and retained storage references |

Unknown is distinct from not applicable, externally reported and synthetic. A
certificate may be absent; do not invent evidence. Preserve imported calibration
coefficients even when the original fitting points are unavailable, and clearly
describe that limitation. An imported reviewed curve is not necessarily refittable.

### 4.2 Initial supported calculations

Ship a bounded set that supports the two acceptance workflows:

1. Already reported values with external calibration provenance: retain and
   normalize compatible units without applying the instrument calibration again.
2. Explicit affine sensor correction where the method establishes that the raw
   signal and reference relationship is affine. This is not a generic optical-DO
   signal decoder.
3. Linear assay calibration with an intercept, explicit fitting direction,
   positive supported weights where supplied, standards, blanks and optional
   sample dilution. Refuse singular/degenerate fits and out-of-domain inputs;
   do not silently force the intercept to zero or extrapolate.
4. DO reporting/concentration calculations for a specifically documented reference
   convention and supported solubility model. Include the model's supported
   temperature, pressure and medium domain in the preset. Unsupported broth
   composition requires an appropriate supplied validated model or remains
   reported DO only. Do not seed a universal `%DO`/pressure/concentration ratio.

Preserve the model name and parameters for unsupported imported nonlinear assays.
Do not pretend to execute them with a linear substitute. Add further model families
as separate changes with their own applicability and independent reference examples.

For dynamic contextual inputs, the binding must name the source acquisition and
time-alignment rule. Initially support explicit constants and exact or bounded-prior
matching with a declared maximum age. Missing/stale context refuses the dependent
transformation. Do not interpolate or take a whole-run mean without a declared
method; retain the contextual observations actually consumed.

### 4.3 Uncertainty and validation

Retain reference uncertainty, repeated observations, coefficient covariance and
calibration fit diagnostics where available. A high R² alone is not an acceptance
criterion: check residuals, coverage of the working range, held-out reference/QC
observations where supplied, and back-calculated standards.

For the supported affine/linear calculations, implement first-order uncertainty
propagation only when the required components and independence/correlation
assumptions are supplied. Otherwise report uncertainty as unknown or partial with
its coverage. Shared calibration parameters introduce shared uncertainty; do not
divide that contribution by the square root of the observation count. Full
uncertainty propagation for every downstream scalar method is a later extension;
preserve the necessary evidence now and do not display unjustified response error
bars. Biological replicate variation is a different quantity.

### 4.4 Binding and application

A binding names the source/acquisition or assay batch, signal/metric, exact
definition and calibration revisions, applicable interval/sample selection,
context inputs, source processing stage, and correction order. Time intervals use
a documented boundary convention (proposed: half-open intervals) so a mid-run
calibration change has one unambiguous owner at the boundary. The system does not
select whichever calibration happens to be newest.

The application plan resolves affected observations and references before mutation.
Its server-owned digest pins source generations, run revisions, calibration and
definition revisions, and the actor's workspace context. Preview reports:

- Selected sources, intervals/samples, observation counts and dependent analyses.
- Representative before/after values and invalid/out-of-range/missing-context counts.
- Corrections already applied upstream, including blank and dilution handling.
- Completed/published evidence that remains fixed and active analyses needing refresh.

Preview work is bounded; large applications use the existing durable preparation
and ingestion work patterns with explicit admission limits. There is no unbounded
synchronous traversal of all workspace observations.

Apply rechecks the plan and authority, stages a new normalization generation through
the existing ingestion/correction machinery, then publishes atomically at the
existing source/run transaction boundary. Across a multi-source batch, report each
source's durable outcome truthfully; do not promise a single giant transaction.
Advance each affected run's data revision exactly once per successful publication,
preserve original values and bytes, and replay existing curation by stable identity.
Failed staging leaves the prior current generation and result usable. Retries reuse
command/job identity and cannot apply a correction twice.

For a result already expressed in final calibrated and dilution-corrected units,
the plan records that stage and does not repeat those operations. A later correction
that requires unavailable raw signals cannot be reconstructed from a reported
number alone. Reversal republishes the selected prior interpretation through the
same supported mutation path and records a new action.

### 4.5 Evidence retained with results

Observation provenance pins the source value/unit, transformation sequence, exact
definition/calibration/context revisions, effective parameters, model implementation,
uncertainty coverage and the resulting value/unit. Retain relevant calibration
records and files once and reference them from observations and result manifests.
Extend retained artifact roles deliberately; existing source-pin roles are closed.

Results freeze the consumed evidence. Refresh uses the current explicitly applied
interpretation and preserves earlier results, manifests, completed-study pins and
published evidence. Saving a new calibration alone does not recalculate old data.
Changing the evaluator implementation may refresh a derived result under existing
policy; changing normalized calibration values requires reprocessing first.

Reuse the existing history and scientific-difference APIs. Differences identify
definition meaning, calibration, contextual inputs, selected observations,
uncertainty, units, exclusions and scalar values separately from build metadata.
Retained historical reads never resolve a missing historical calibration from
today's record.

## 5. Scientist workflows

Extend the existing metric library and run/assay surfaces using the repository's
frontend design guidance during implementation. Do not create a separate catalogue
application.

1. **Choose or author a metric:** search global and workspace definitions; inspect
   meaning and requirements; use a preset, customize it, or create a definition.
   The editor shows only inputs relevant to the chosen source representation/model.
2. **Review a definition change:** inspect the complete revision and field diff,
   its validation scope and affected bindings; save or activate. Restore and global
   preset adoption both create explicit new revisions.
3. **Record calibration:** enter/import standard observations or externally supplied
   coefficients, identify the instrument/batch and conditions, inspect the fitted
   curve, residuals, range and uncertainty coverage; save a revision.
4. **Bind and apply:** select the acquisition/assay batch and interval/samples,
   declare upstream corrections and context, inspect the impact preview, and apply.
5. **Inspect results:** follow processing status, view current/pending/failed states,
   compare retained results and follow calibration evidence back to its references.

No extra reviewer is needed for a scientist to accept their own declared assumptions.
The UI distinguishes incomplete computational inputs from an author-created
definition that has not received global catalogue review. Custom valid metrics
remain usable.

## 6. Commit-by-commit implementation sequence

Each item is one focused logical commit with its own relevant tests and documentation.
Suggested subjects are conventional commits under 50 characters. Dependencies are
explicit; independent development is possible but not required. No subagents or
external work are started by this plan. A work package is not merge-ready until
its integrated behavior and required gates pass. Do not expose private creation
before scoped reads, admission and publication fencing are complete; do not add a
temporary runtime flag to work around that ordering.

### A. Definition foundations — commits 01–10

**01 — `docs(metrics): define ownership and history`**

- Append dated decisions to metric identity, workspace ownership and the affected
  scientific contracts; add a calibration contract and update contract inventories.
- Lock identity/customization rules, snapshot semantics, scoped admission, calibration
  boundaries and error behavior. Inventory every metric reader/writer and agree the
  lock order. Record legacy-evidence treatment without rewriting original decisions.
- Verify: contract links and route/writer inventory consistency. Depends on: none.

**02 — `fix(metrics): retain all definition fields`**

- Complete `metric_revisions.py` snapshots, including qualifiers and the effective
  linked sub-metric configuration where it forms definition content. Audit all edit,
  review, retirement and operator writers for the same snapshot path.
- Verify: one focused round-trip/edit test covering the omitted scientific fields;
  historical incomplete records stay unchanged. Depends on: 01.

**03 — `feat(metrics): store immutable revisions`**

- Add an append-only migration and writer changes so creation and every new saved
  state have an immutable full snapshot, parent, structured diff and content digests.
  Reuse `MetricRevision`; retain the current row as the active projection.
- Capture existing current definitions truthfully; distinguish legacy incomplete
  snapshots. Enforce immutable revision content and prevent referenced-history deletion.
- Verify: populated upgrade, concurrent edits, revert-as-new-revision and legacy
  byte preservation. Depends on: 02.

**04 — `feat(metrics): add workspace ownership`**

- Add ownership and customization-parent references to existing metric identities,
  preserving global rows/codes. Revisions inherit immutable identity ownership.
- Add database enforcement for global-or-same-workspace references, including
  sub-metrics and customization parents; a nullable owner alone is insufficient.
- Verify: global use, private same-workspace use, cross-workspace writes refused at
  the database, and ownership changes refused. Depends on: 03.

**05 — `feat(metrics): scope catalogue resolution`**

- Update resolver, list/detail/history, selected-ID reads, mappings and chart/response
  discovery to see globals plus the selected workspace. Audit all catalogue loads
  and caches, including background ingestion, assays, screening and exports.
- Preserve explicit mappings and return ambiguity for overlapping visible names;
  scope cache identities. Classify routes and nested visibility.
- Verify: hidden/mixed IDs produce generic 404, no foreign candidates or cached
  definitions leak, and existing global-only resolution works. Depends on: 04.

**06 — `feat(science): scope catalogue dependencies`**

- Introduce versioned scoped scientific snapshots/fingerprints and concurrency
  fences. Pin consumed revisions and units; separate scientific from editorial
  changes. Preserve the old global fingerprint protocol for historical evidence.
- Update normalization/assay evidence and preparation dependencies coherently;
  never certify old rows by replacing their version labels.
- Verify: an A-only edit leaves B unchanged; an A publication race is fenced;
  editorial edits preserve scientific eligibility. Depends on: 05.

**07 — `feat(science): admit workspace definitions`**

- Extend existing catalogue registration models/services with workspace active
  registrations through an append-only migration. Reuse the validator and existing
  job admission/publication path; preserve historical global registrations.
- Admit supported scientist definitions without a platform-admin registration step.
  Invalid requirements or unsupported executable models receive concrete reasons.
- Verify: local activation/use, foreign-plan refusal, supersession race and unchanged
  legacy retained reads. Depends on: 06.

**08 — `feat(metrics): enable scientist authoring`**

- Add scoped create/customize/revise/activate/retire commands with existing command
  receipts, exact revision preconditions, authorization and audit. Activation binds
  the admitted revision; draft saves do not replace it.
- Implement parent comparison and explicit global-update adoption; ensure active
  definition and registration publication are coherent.
- Verify: scientist succeeds, technician cannot author, stale edits refuse, retries
  do not duplicate revisions and no-op saves do not create history. Depends on: 07.

**09 — `feat(metrics): expose scientist definitions`**

- Extend existing metric library API clients, strict schemas, picker and editor to
  show global/workspace scope, customize/create actions and activation readiness.
  Reuse existing layout and authorization discovery.
- Verify: focused editor/picker tests plus desktop, narrow-screen and keyboard checks
  against the local app. Depends on: 08.

**10 — `feat(metrics): show revision comparisons`**

- Add full revision inspection, field differences, restore-as-new-revision and
  explicit preset-update adoption with conflict choices. Show scientific versus
  editorial changes and truthful incomplete legacy history.
- Verify: local customization survives global update; restore retains both revisions;
  accessible history navigation and focus restoration. Depends on: 09.

### B. Inputs and calibration foundations — commits 11–16

**11 — `feat(metrics): declare contextual inputs`**

- Add the versioned typed requirement schema and model registry interface; validate
  units, finite values, applicability, conditional requirements and processing stage.
  Extend the existing definition snapshot, editor and activation checks.
- Verify: correct conditional requirements, explicit dimensionless handling,
  incompatible/missing context refusal and unknown model rejection. Depends on: 08.

**12 — `docs(metrics): specify preset validation`**

- Inventory every seeded metric and unit: quantity, basis, source representation,
  applicable models, missing contextual requirements, known limitations and evidence.
  Distinguish globally reviewed, synthetic and unfinished presets.
- Specify independent DO and assay examples and boundary/refusal cases before
  implementing their calculations. Check chosen primary sources directly.
- Verify: catalogue coverage is complete; no seed is labeled reviewed merely because
  it already exists. Depends on: 11.

**13 — `feat(calibration): retain calibration evidence`**

- Add workspace calibration identities/revisions, reference observations, applicability
  and original-file references with immutable history. Extend the existing retained
  storage accounting and supported artifact roles for calibration attachments.
- Define performed/entered/effective time separately and pin imported-model provenance.
- Verify: populated migration, same-workspace constraints, immutable revisions,
  attachment integrity/accounting and missing historical evidence. Depends on: 11.

**14 — `feat(calibration): evaluate linear models`**

- Implement the bounded affine and linear-assay evaluators with explicit model
  direction, weighting, intercept, blank/dilution stages, domains and uncertainty
  coverage. Retain points, coefficients, residuals and covariance when available.
- Verify: independently calculated examples; singular fit, non-finite input,
  unsupported extrapolation and double correction refuse. Include a known shared
  calibration-uncertainty example. Depends on: 12, 13.

**15 — `feat(calibration): define DO calculations`**

- Implement the selected DO reporting/reference model, its context requirements and
  supported solubility domain. Keep reported instrument values usable without raw
  sensor reconstruction; do not implement an unspecified optical-sensor transfer curve.
- Verify: independent reference values, pressure units, temperature/domain bounds,
  missing medium assumptions and upstream compensation handling. Depends on: 12–14.

**16 — `feat(calibration): author calibration records`**

- Add scientist commands and bounded viewer reads for calibration creation/revision,
  reference-data import, calculation preview and retirement. Preserve original
  standard readings and point-exclusion reasons. Add route classifications.
- Verify: same-workspace nested identities, stale edit and idempotency behavior,
  fit preview agreement, externally reported and synthetic records. Depends on: 14, 15.

### C. Application and retained results — commits 17–21

**17 — `feat(calibration): plan observation bindings`**

- Add explicit binding identities and history for acquisitions/batches, intervals,
  samples, upstream processing stage and context sources. Implement bounded impact
  planning and exact/bounded-prior contextual matching with retained origin IDs.
- Verify: interval boundaries, overlapping ambiguous bindings, missing/stale context,
  mixed-workspace references and stale impact plans. Depends on: 16.

**18 — `feat(science): pin calibration provenance`**

- Extend observation/application evidence and versioned retained manifest schemas
  with definition, calibration, context and transformation pins. Add immutable
  database relationships and old/new codecs before publishing calibrated generations.
- Verify: retained file/hash integrity; original legacy serialization unchanged;
  calibration/context history cannot be deleted beneath retained results. Depends on: 17.

**19 — `feat(ingestion): apply calibration models`**

- Integrate the supported evaluator into shared normalization and assay ingestion,
  including manual assays, corpus writes and reprocessing. Preserve source values,
  processing-stage declarations, units and uncertainty coverage in generation evidence.
- Preserve acquisition/projection identity and existing quality/curation semantics.
  Build dependency fingerprints from the actual transformations and context used.
- Verify: observed CSV/assay round trips, upstream calibrated values unchanged,
  no double dilution, context-origin pins and existing uncalibrated imports. Depends on: 18.

**20 — `feat(calibration): publish revised applications`**

- Add explicit apply/reverse commands through existing correction and ingestion job
  machinery. Revalidate impact-plan pins, stage replacement generations and replay
  curated actions. Preserve per-source atomic publication and durable batch outcomes.
- Verify: stale preview refusal, concurrent source edit, failed staging, retries,
  exactly-once run revision advancement and retained exclusion replay. Depends on: 19.

**21 — `feat(responses): compare calibration changes`**

- Extend current response dependencies, history and typed differences to describe
  calibration/context/definition evidence and uncertainty coverage. Explicitly applied
  new generations trigger normal bounded refresh; saving a record alone does not.
- Verify: changed value and same-value changed evidence; failed refresh preserves
  prior success; completed/published pins remain unchanged; no cross-workspace
  invalidation or older publication regression. Depends on: 20.

### D. Usable workflows — commits 22–23

**22 — `feat(calibration): add calibration editor`**

- Add calibration entry/import and history to the existing metric/run/assay surfaces:
  instrument/batch, standards, curve/residual preview, range, conditions, uncertainty
  coverage and original evidence. Include the upstream-reported-value path.
- Verify: focused form/import tests and real local desktop/mobile/keyboard checks;
  missing data is explained without showing a misleading valid fit. Depends on: 10, 16.

**23 — `feat(calibration): show application impact`**

- Add binding selection, contextual inputs, before/after impact, apply/reverse and
  processing status. Link resulting analysis changes to existing response history.
  Reuse command preconditions; a stale plan returns to preview rather than applying
  a different selection automatically.
- Verify: real local end-to-end revision/application/refresh, error recovery,
  repeat-click behavior and preserved completed results. Depends on: 21, 22.

### E. Synthetic evidence and delivery — commits 24–28

**24 — `feat(synth): add DO calibration history`**

- Extend the reconciled corpus generator's truth/schema and adapter with one
  documented DO calibration sequence, observation bindings and explicit context.
  Distinguish hidden process truth, sensor observations and applied interpretation.
- Include a mid-run change or justified retrospective correction. Reuse an existing
  QA/campaign run so the nine-study/180-run design remains intact.
- Verify: independently checked selected observations, supported time alignment,
  preserved raw readings and actual HTTP-loaded history. Depends on: 21, recovered
  core/CHO or E. coli support, and reconciled corpus adapter.

**25 — `feat(synth): add assay calibration history`**

- Add an assay standard curve, standards/blanks, explicit sample dilution, a revised
  curve and a known out-of-range case within existing corpus runs. Retain synthetic
  calibration identity and source artifacts through the real import path.
- Verify: independent concentration calculations, dilution applied once, shared
  calibration evidence, truthful exclusions and before/after retained results.
  Depends on: 24 and the relevant functioning organism output.

**26 — `test(science): cover calibrated workflows`**

- Extend the existing fixed scientific profile with bounded DO and assay scenarios;
  keep independent arithmetic separate from generated expected output. Adopt any
  intentional baseline changes with the documented candidate/diff procedure.
- Verify: all cases accounted for, altered-calibration perturbation fails, same-value
  changed evidence detected, historical source bytes unchanged. Do not regenerate
  old fixtures just because the new simulator changed. Depends on: 23–25.

**27 — `test(calibration): verify upgrade and scale`**

- Add focused populated-upgrade and realistic data-volume coverage beside existing
  small deterministic tests. Measure calibration sharing, contextual lookup,
  impact planning, application/reprocessing and retained evidence growth.
- Rehearse file-inclusive backup/restore with both old and new result formats.
  Verify failure leaves prior observations/results usable; no fabricated legacy
  calibration evidence. Depends on: 26.

**28 — `docs(calibration): document verified delivery`**

- Finish scientist and operator instructions, preset validation coverage, supported
  domains, corpus walkthroughs and unresolved extensions. Record actual gate,
  migration, browser, capacity and restore evidence at the tested commit.
- Run final integration gates, keep the PR draft during iteration, and make it ready
  only with the required evidence. Deployment to persistent environments remains a
  separate concrete release action. Depends on: 27.

## 7. Review and integration boundaries

Suggested review packages follow behavior rather than one PR per commit:

| Package | Commits | Merge evidence |
| --- | --- | --- |
| Complete history | 01–03 | Existing global behavior preserved; accurate immutable revisions and populated upgrade |
| Scientist definitions | 04–10 | Private authoring, scoped discovery/admission, historical results, actual library workflow |
| Context and calibration records | 11–16 | Reviewed examples, bounded pure models, immutable scoped evidence and authoring API |
| Calibration application | 17–23 | Complete prepare/apply/reprocess/refresh workflow and scientist UI |
| Corpus and delivery | 24–28 | Two real synthetic walkthroughs, scientific profile, scale and restore evidence |

Each schema change appends a revision to the then-current migration head; do not
reserve revision IDs now or edit the frozen baseline. Application writers and
database constraints must agree at each merge boundary. Backend work owns migration
ordering; UI work follows verified API shapes. Documentation accompanies each change.

Use existing repository test families for comparable behavior, including metrics,
resolver/mapping, catalogue readiness/epochs, assay ingestion, samples, curation
replay, response refresh/history and scientific regression. Add focused new files
only for genuinely new calibration domains. Scratch calibration probes, large
generated corpora, PDFs, credentials and execution logs do not become test fixtures
or commits by default.

Use canonical Make targets. During development use appropriate focused/changed
targets; run `make ci-changed BASE_REF=origin/main` at package integration and
`make ci` before the final push of each merge-ready package. The scientific profile
must pass completely, not just a selected case. Run `make ci-scale` for ingestion,
corpus-loading, reset or measurement-lineage changes and before release. Both test
DSNs must target the same guarded disposable database; do not run reset-owning gates
concurrently against one base. Keep UI verification on the local in-app browser.

Historical formats require explicit compatible readers because retained evidence
already exists; do not add unrelated fallback layers or feature flags. Existing
authority, capacity, cancellation, deadlines and publication fences continue to
apply. New calibration files participate in retained storage reservations and
backup/restore. Definition snapshots should be modest; measure attachment and
observation evidence growth rather than extrapolating that assumption to all data.

## 8. Acceptance checklist

- [ ] Global defaults can be used directly and each preset states what was checked.
- [ ] A scientist creates/customizes/revises a metric without platform-admin work.
- [ ] Workspace B cannot discover or use A's private definitions/calibrations.
- [ ] Concurrent edits and retries cannot lose updates or duplicate revisions.
- [ ] Complete new definition and calibration snapshots/diffs remain inspectable.
- [ ] Legacy incomplete history is preserved and clearly identified.
- [ ] Global updates never silently overwrite workspace customizations.
- [ ] Missing required context blocks only the operation that needs it.
- [ ] Unit conversion, calibration, blank correction and dilution have explicit order.
- [ ] Already corrected source values are not corrected again.
- [ ] Calibration changes bind exact intervals/batches/samples and revisions.
- [ ] Invalid fits, unsupported domains and stale context produce truthful outcomes.
- [ ] Application preview and apply agree or reject a stale plan.
- [ ] Reprocessing preserves original source evidence and existing curated exclusions.
- [ ] New active results coexist with old results and fixed completed/published pins.
- [ ] Same scalar with changed calibration/context is shown as changed evidence.
- [ ] DO and assay examples work through the real local app and independent checks.
- [ ] Corpus integration preserves nine studies, 180 runs, 124 bound runs, 56 history
      runs and the single unexecuted design unit; calibration records add no fake runs.
- [ ] Existing scientific profile, new scenarios, populated upgrade and scale pass.
- [ ] File-inclusive restore reproduces both historical and new retained evidence.

## 9. Scientific references and validation boundaries

These sources inform the design; the references are not evidence that an
unimplemented fermPlot model has been validated. Commit 12 checks the exact
equations, domains and numeric reference examples selected for implementation.

- [NIST: metrological traceability](https://www.nist.gov/metrology/metrological-traceability)
  explains calibration, conditions, reference chains and measurement uncertainty.
  A calibration certificate alone does not establish traceability of each result.
- [NIST: uncertainties of calibrated values](https://itl.nist.gov/div898/handbook/mpc/section3/mpc367.htm)
  discusses uncertainty in results corrected using a calibration curve.
- [Hamilton: variables impacting optical DO calibration](https://www.hamiltoncompany.com/knowledge-base/article/what-variables-impact-an-odo-calibration)
  describes the relevance of calibration temperature, pressure and humidity.
- [Hamilton: DO sensor calibration](https://www.hamiltoncompany.com/knowledge-base/article/do-sensor-calibration)
  describes sensor calibration conventions and concentration/solubility considerations.
  Its sensor-specific guidance must not be generalized into a universal broth model.

Follow-up model families include nonlinear assay curves, further medium-specific DO
models and fuller downstream uncertainty propagation. Record unsupported conditions
explicitly and keep importing already reported observations possible. The first
release establishes an extensible, validated path; it does not claim every possible
measurement method or matrix has already been covered.
