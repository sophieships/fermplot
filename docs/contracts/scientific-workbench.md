# Scientific Workbench Contract

**Status:** Accepted on 2026-09-05.

This contract governs the scientific workbench's intended behavior. Acceptance does
not establish implementation, deployment, repaired legacy data or scientific approval.
The [workspace boundary](workspace-ownership.md), [metric identity](metric-identity.md),
[measurement rules](measurement-rw.md), [source interpretation](source-interpretation.md),
[run data](run-data.md), [comparison](run-comparison.md) and
[ingestion worker](ingestion-worker.md) contracts remain authoritative for existing
behavior. Changes to their locked decisions require dated amendments; this contract
does not silently change ingestion or source replacement rules.

## Product boundary

All seven product areas are required outcomes. They permit useful partial
releases; an unfinished capability remains unavailable rather than appearing complete.

| Product area | Outcome |
| --- | --- |
| Input trust | Interpretable, separately identified observations, coherent reads and verified catalogue/legacy readiness. |
| Study planning | First-class experiments, explicit roles and planned/recorded conditions, execution bindings, references, lifecycle/history and atomic upload into a planned slot. |
| Study outcomes | Explicit scalar calculations, retained executions/manifests, prepared matrices, descriptive summaries and deliberate recomputation. |
| Saved evidence | Immutable saved comparisons, response tables and KPIs, draft boards and code-owned starter templates. |
| Published reports | Human-reviewed frozen narrative/figures, retained HTML/PDF exports and recoverable evidence. |
| Agent workflow | Narrow delegated local MCP discovery, queries and attributed draft evidence with a human review handoff. |
| Screening | Reviewed culture/assay imports, physical sample and technical-replicate lineage, atomic batches, plate/table review and planned follow-up copying. |

Study planning includes creation/editing, roles, separate planned and recorded
conditions, existing-run binding and preserved history, alongside the other study
planning requirements above. Descriptive methods are the pilot assumption; the actual
study question, representative data and human scientist review must be obtained before
scientific activation.

The per-area contracts are indexed in [the documentation guide](../README.md#contracts).
The binding decisions and dated amendments below remain authoritative; accepting
an area does not enable its [capability gate](../ops/workbench-capabilities.md).

## Binding decisions

| ID | Decision |
| --- | --- |
| D01 | Bench/process-development study review is the core pilot. Screening is a separate required extension; its physical-unit and replicate guarantees are not optional. |
| D02 | Preserve the modular monolith, PostgreSQL, Next.js, ECharts, TanStack and workspace ownership. No replacement platform or generic expression engine. |
| D03 | A Run has at most one home experiment. References do not move it. A planned unit has zero or one current execution; moves and rebindings preserve earlier plan/context history. |
| D04 | Typed relational factors and conditions are authoritative. Planned and recorded assignments coexist; missing recorded values never inherit planned values. JSONB holds validated metadata/layout and immutable specifications/snapshots. |
| D05 | Stable acquisition identity precedes series grouping. Select explicitly per run or by `unique_eligible_acquisition:v1`; multiple eligible acquisitions are ambiguous. UUID, filename, metric ordering and absence of duplicate timestamps do not establish equivalence. |
| D06 | One versioned specification and evaluator serve admitted analyses, study responses and saved evidence. Initial methods are `min:v1`, `max:v1`, `sample_mean:v1`, `last:v1` and `event_value:v1`. No implicit source union or chart-decimated scalar inputs. |
| D07 | Plots default to good+suspect with quality glyphs; responses default to good-only with an explicit good+suspect option. Bad or uninterpretable-unit observations cannot enter new published scientific summaries. Persist the effective policy. |
| D08 | Scientific reads capture revisions, data and consumed definitions coherently. Preserve decimal-string `runs.data_revision`, `scientific-dataset-v2`, immutable revision/catalogue-pinned datasets and existing current-data cache/error behavior. A chart snapshot is not historical input retention. |
| D09 | Catalogue fingerprints identify content; frozen relevant definitions support replay. An epoch or equivalent bounded mechanism must fence freshness/publication against concurrent semantic changes. Experiment context revisions cover conditions, roles, bindings and membership only where consumed. Recompute is manual. |
| D10 | Each new scalar execution is immutable and references one retained, checksummed input manifest with bounded input chunks. Prepared results are current pointers, not history. Reuse execution history rather than introducing a competing engine or repeated giant ID arrays. |
| D11 | Experiment completion freezes a domain milestone with context and scalar pins or explicit unavailable states. Report publication separately freezes authored evidence. Completion neither publishes a report nor calculates replacement numbers. |
| D12 | Saved kinds are `timeseries`, `response_table`, `kpi` and `markdown`. One board model supports grid/document layouts; publication uses document mode. No arbitrary HTML, SQL, chart callbacks/options, remote assets or nested composites. |
| D13 | Refresh is an explicit command; reads report freshness without enqueuing work. Starter templates are immutable code-owned versions with complete bindings, no private template authoring or automatic upgrades. |
| D14 | Publication requires current authorization, fresh coherent pins and explicit human acknowledgment. Historical mixed-input publication is excluded. Later changes leave published pins/narrative untouched and are shown separately. |
| D15 | Retain published payloads, final HTML/PDF bytes, source bytes and interpretation/curation provenance. Computational replay covers the five scalar methods and separately approved existing methods, not arbitrary algorithms or reconstruction from decimated charts. |
| D16 | Share command idempotency across experiments, artifacts and jobs: workspace+principal+operation+key with a canonical body/path/precondition hash. Successful reference-only receipts last for the result's lifetime; secrets never enter receipts. |
| D17 | New versioned edits require `If-Match`: missing 428, stale 412. Input, binding, lifecycle and idempotency conflicts use 409. Preserve existing endpoint codes, including `comparison_revision_mismatch` and retry conflicts. |
| D18 | New durable domain, history, result and publication writes commit with their required audit atomically. Audit failure aborts the new command regardless of existing ingestion strict/non-strict settings. |
| D19 | Reuse fenced attempts through separate typed response/materialization/export/import jobs and actual deadlines. Do not fabricate source-bound ingestion jobs or migrate existing ingestion into a generic queue. |
| D20 | Delegation uses hash-only expiring human-issued credentials and local stdio MCP. Agents may discover/read/query/preview and author draft evidence, never mutate science, study design, catalogue or membership, publish, enqueue report exports or mint credentials. |
| D21 | The pilot catalogue is a small platform-admin-approved global set. Unknown private imports cannot create global definitions. Private metric authoring and a general dimensional expression language remain deferred. |
| D22 | Configured row, byte, payload, concurrency and time ceilings are enforced policy limits, not capacity claims. Measure the supported envelope on identified hardware before activation and lower limits when needed; never silently truncate. |

## Selection, identity and retention

The [scientific specifications contract](scientific-specifications.md) owns the
closed method schemas and pure evaluation semantics.

Event matching uses exact time equality, latest time at or before the event for
`prior`, earliest time at or after it for `next`, and minimum absolute distance for
`nearest`. Tolerance is inclusive. Ambiguity concerns ties at the winning
instant/distance, not every case with multiple candidates inside tolerance.
`sample_mean` is an arithmetic observation mean, not a time-weighted mean or a
biological-replicate average. Only independently accepted existing methods may make
new scientific claims; preserve earlier unvalidated results with honest provenance.

Acquisition/origin identity distinguishes independent probes and technical replicates,
including interleaved streams with no duplicate timestamps. Preserve positive assay
reprocessing and stable physical Sample/SampleImport lineage under the source contract;
those guarantees do not by themselves establish full acquisition identity. Culture
executions and technical assay wells remain distinct: assay wells never manufacture
independent Runs or overwrite physical sample collection time.

Capture input rows, effective specifications, source/parser identities, definitions,
quality/time interpretation and revision vectors in one scientific read snapshot.
Publication checks authority and the dependency vector in a fresh transaction; never
reuse a memoized digest to assert that later inputs are unchanged. Old computation
may remain historical but cannot overwrite a newer current pointer or be labelled
fresh. Matrix/freshness reads use prepared results and bounded dependency checks,
not observation scans or implicit computation.

Before retained scalar writes, establish workspace storage quotas/reservations,
checksummed immutable chunk finalization and replay after an isolated restore.
Per-job limits do not bound accumulated retained storage. Publish database references
only after files are durable; successful evidence and source provenance have no
automatic expiry while their owning workspace/results are retained. Extend restore
proof to publication payloads and final export bytes before report activation.
Catalogue/assay adoption does not prove historical curated time-series values safe;
unsafe legacy inputs require inventory and repair or explicit containment.

## Command authority, locking and atomicity

Perform visibility/role checks for safe early rejection, then recheck live authority
inside the command transaction before returning even a previously successful receipt.
Serialize the scoped idempotency key first. Lock only required rows in this order:

1. Workspace, including its relationship mutex when a predecessor/cycle edit needs it.
2. User or ServicePrincipal.
3. UserSession or applicable delegated credential.
4. WorkspaceMembership.
5. Experiment IDs sorted.
6. Run IDs sorted.
7. Response-definition IDs sorted.
8. Artifact/board IDs sorted.
9. Job/control row.
10. Catalogue epoch or equivalent publication fence.
11. Required audit chain, after all domain locks.

The credential-before-membership order preserves compatibility with existing
password/session writers. Use shared authority locks where possible; do not serialize
ordinary commands behind an exclusive workspace lock. No new command takes further
domain locks after acquiring the audit chain. Catalogue mutation locks its records
before advancing the epoch; publication does not acquire catalogue-record locks after
its epoch fence. Upload into a planned slot takes Experiment locks before Run/science
locks. Cancellation/reapers never hold a job row while awaiting domain locks.

Validate intersecting operations against existing writers before enablement. New
commands require a measured whole-command deadline and bounded busy outcome, including
contention on ingestion's global audit lock. A timeout rolls back domain changes,
history, audit and receipt together, leaving the same key safe to retry. A live
worker's heartbeat or crash recovery is not proof of bounded progress.

After current authorization, an identical successful key/hash replays its original
reference receipt before checking an already-advanced version. A changed request
under the same key conflicts; clients fetch current state separately. Token creation
is a show-once exception: lost secret delivery permits metadata recovery/revocation,
never secret retention in a receipt. New job publication also checks current attempt
token, lease, authorization and generation; cancelled, expired or superseded attempts
cannot attach visible output.

## Access, publication and evidence gates

Authorization is independent of freshness. Workspace ownership and correct parent
chains require database constraints as well as safe application checks. Historical
private evidence can survive source archival, but restricted credentials must cover
its complete frozen dependency set. Hidden dependencies hide the whole object;
current revocation prevents reads without rewriting stored evidence. Delegated routes
are explicitly allowlisted and default-denied, with no ambient-cookie fallback or
generic API proxy. Recheck queued authority before execution, attachment and retrieval.

Human publication pins exact coherent materializations, scalar executions, context,
narrative and renderer identity. Refreshing a draft does not silently rebind narrative
citations. Export renders validated frozen payloads without network/user execution,
uses bounded fenced workers and retains final bytes for identical downloads.

Activate only capabilities with applicable scientific oracles, ownership/concurrency,
resource, UI and migration/restore evidence on the actual candidate. Fixtures and code
presence are not passing evidence; human scientific approval cannot be inferred.
Migrations remain append-only and preserve populated data. Actual deployed repair and
restore state must be distinguished from source or local test success.

Automatic refresh/subscriptions, private metrics/templates, generic ratios or
expressions, AUC/slope/regression, inferential statistics, DoE generation, control
charts, arbitrary instrument dialects/multi-run time-series imports, external datasets,
hosted HTTP MCP/OAuth and unattended principals need separately accepted contracts and
scientific/access evidence. They are not implied by the product areas above.

## Active response refresh and history amendment (2026-09-12)

For planning and responses, opening an editable analysis may issue a separate
authorized refresh command for the bounded selected run/response set when scientific
dependencies changed. This supersedes D09's manual-only recompute requirement and
D13's explicit-human-only refresh requirement for that selected workflow. GET reads
remain free of side effects; a client opening the view sends the command using its
current authority. Deployment does not enqueue all workspaces, and automatic opening
does not paginate or recursively refresh an entire corpus.

The server resolves and deduplicates dependency identities including effective
specification, run data, catalogue, active pilot plan, evaluator and input preparation.
Repeated/concurrent openings do not create duplicate matching work. A terminal failed,
cancelled or expired refresh does not automatically resubmit the same dependency set;
deliberate resubmission uses current authority. Existing signed-expiry, revocation,
membership, role, capability, command receipt and publication fences remain required.

New successful results advance the live pointer while preserving immutable previous
executions and evidence. Pending or failed refresh leaves the last successful value
available with its actual freshness and job status. Completed experiment snapshots,
publications and narrative pins remain unchanged. A visible change notice and bounded
history/comparison expose scientific differences in values, units, outcomes, selection,
windows, quality/exclusions and provenance, even when the scalar is unchanged.

Execution/build identity remains provenance and a refresh dependency; no manual
per-build behavior-classification attestation is required. Preserve meaningful method
and schema identifiers, byte-integrity checks and exact released-image recovery.
Changes in data/settings/software context are identified separately; a difference
does not by itself establish which changed dependency caused it.

History remains subject to current retained-storage quotas and capacity admission.
Exhaustion refuses new writes without deleting existing evidence. Cold storage,
automatic deletion, longer-lived job authority and unattended principals remain
deferred. Development and synthetic
verification are authorized; real-pilot scientific approval and production activation
retain their release gates in [#934](https://github.com/sophieships/fermplot-redesign/issues/934).

## Alpha owner answers for the #934 release gates (2026-10-14)

Recorded from the owner's answers on
[#934](https://github.com/sophieships/fermplot-redesign/issues/934). They apply to the
alpha deployment, which has one user.

| Gate input | Answer |
| --- | --- |
| Scientific reviewer and release owner | Sophie |
| Pilot users and expected concurrency | Sophie only; one concurrent user |
| Metric/unit/basis allowlist | The metrics already in the alpha pilot catalogue |
| Monthly spending ceiling | $60 USD for the alpha host |
| Release window and interruption | Any time, with no notice window; alpha only |
| Job expiry and retention | Keep the current signed expiry and current retention |

The ceiling comes from AWS Cost Explorer for region us-west-1, which holds only the
alpha host (t4g.medium, launched 2026-09-20): $14.04 measured for 2026-09-20..30,
$16.44 measured for 2026-10-01..13, a flat rate of about $1.27 a day. The ceiling is
1.5 times the full-month rate (about $39.40, so $59.10), rounded up to the next $5: $60.

The permitted dataset and workloads below come from read-only queries on alpha's
database on 2026-10-14, posted on #934.

| Gate input | Answer |
| --- | --- |
| Permitted dataset | The synthetic `alpha-studies` corpus, generated by `scripts.synth_data.generate --campaign alpha_studies` ([Designed alpha studies](../company-scale-synthetic-data.md#designed-alpha-studies)), plus CSV exports that alpha users upload into their own workspaces |
| Normal workload | One user uploading one CSV at a time. The one tester upload (2026-10-09) is 20,255 bytes: 2,021 measurements, 17 metrics, 193 time points over 48 h |
| Largest workload | The `alpha-studies` workspace as loaded on 2026-09-20 (generator revision `v4-mechanistic-2`): 180 runs, 10.9 MB of CSV, 1,582,755 measurements, 9 experiments and 370 response jobs recomputed in 22 minutes; largest file 143,892 bytes with 20,423 measurements; database 4,357 MB |

Alpha pilot question: using fermplot's descriptive methods only, which induction
temperature and IPTG concentration maximise FP-101 titer at harvest without acetate
exceeding 2 g/L, and do the two interact (FP-101 induction temperature × IPTG DoE, both
blocks)? A real-lab pilot names its own question before its data is activated.

Adding users, widening the allowlist, raising the ceiling, or a deployment other than
alpha needs new owner answers.
