# Immutable artifacts and explicit materialization

Locked decisions for the artifact graph, its five kinds, its canonical JSON profile and
the commands that publish saved evidence. Related contracts:
[typed scientific queries](scientific-queries.md),
[retained scientific inputs](retained-scientific-inputs.md),
[scientific response jobs](scientific-response-jobs.md),
[jobs](jobs.md),
[workspace ownership](workspace-ownership.md).

## The graph and what the database enforces (2026-09-06)

The graph has six tables. `artifacts` is a workspace-owned identity; `artifact_versions`
is its immutable definition history; `artifact_input_manifests` is the frozen input
identity of one capture, with `artifact_dependencies` as its ordered normalized edges;
`artifact_materializations` is the immutable saved payload;
`artifact_materialization_requests` names the preparation a command could not complete,
and the job with the same id runs it ("Typed asynchronous materialization").

Parent chains are relational, not advisory.

- A version's foreign key to its artifact carries the **kind**, so a version can never
  describe a different kind from the artifact that owns it.
- A materialization names its own `(version_id, artifact_id, workspace_id)`.
- `artifacts.head_version_id` references `(id, artifact_id, workspace_id)` on
  `artifact_versions`: the head version must belong to that artifact.
- `artifacts.head_materialization_id` references
  `(id, version_id, artifact_id, workspace_id)` on `artifact_materializations` **together
  with** `head_version_id`: the head materialization must belong to the head version.
- Both head foreign keys are `DEFERRABLE INITIALLY DEFERRED`, so one transaction creates
  an artifact, its first definition and its first evidence, or none of them.
- A dependency edge names exactly the identity columns its kind is defined by and leaves
  the rest null, so one composite foreign key per kind is the only chain that can be
  satisfied: an acquisition edge names its own run, a response-result edge names the
  execution, that execution's own result, that execution's own retained scalar manifest
  and the exact spec version of its own response in its own experiment.
- A `data_source` edge always carries `source_sha256`. The column is nullable because
  the edge table is one discriminated shape, but the shape check requires the digest for
  this kind, so a pinned source is always verifiable evidence rather than a bare row
  reference. Preparation refuses a series over an undigested source with
  `422 artifact_source_unverified` instead of letting the shape check answer `500`.
- The shape check also requires every identity column a kind does **not** name to be
  null, so a `run` edge cannot carry a response, spec version or scalar-manifest identity
  whose companion columns are null and whose composite foreign key therefore never runs.
  Only a `run` edge can carry a catalogue scope map, in place of its epoch. A dependency
  read returns only identities its edge's kind actually pins.
- A `response_result` edge is checked against the execution it names: the pinned
  execution's `analysis_runs.parameters` must equal the pinned spec version's `spec`, and
  the pinned scalar manifest must belong to the pinned run and workspace. That is the
  same pairing `experiment_completion_scalar_pins` enforces, so one response's retained
  scalar cannot be labelled as another response's evidence.
- A manifest declares its `edge_count` when it is written and can never gain another
  edge: a deferred constraint trigger refuses an insert whose `ordinal` is at or above
  that count, and the ordinals below it are already taken by the edges the manifest was
  published with. Deferring it leaves the composite foreign keys to answer a malformed
  edge first.
- While an artifact pins a `data_source`, that source keeps the exact upload and checksum
  it was captured from: changing `data_sources.checksum` or `uploaded_file_id`, moving the
  upload's `file_path`, or deleting the upload (which would null the association) is
  refused. The existing retention guards recognize only `scientific_manifest_sources`, so
  a chart over a source with no retained scalar needs this one.

Immutability is enforced at the database boundary, not only in the service. Triggers
refuse every `UPDATE`, `DELETE` and `TRUNCATE` on `artifact_versions`,
`artifact_input_manifests`, `artifact_dependencies` and `artifact_materializations`, the
way the retained scientific tables are guarded, so no statement can empty saved evidence.
An artifact identity cannot be deleted at all; it is archived, and once archived its
state, heads, title and version count are frozen. Every artifact update must advance `record_revision`, which is the
`If-Match` ETag.

Every dependency edge references its domain row `ON DELETE RESTRICT`, so a run,
acquisition, source, experiment or immutable execution that an artifact still cites cannot be
removed. These edges introduce **no storage key of their own**: the retention chain is
edge → `data_sources`/`uploaded_files` row → path, and the existing
`retained_storage.assert_retained_paths_unpinned` and `retained_cleanup_referenced`
guards keep covering every retained storage key without change. A future kind that pins a
blob or storage key directly must extend those guards, the writer inventory and the
operator backup enumeration in the same revision.

`ScientificInputManifest` is untouched: it remains the one-run scalar schema v1, and a
multi-run reduced series is never coerced into it. `artifact_input_manifests` is the
honest typed manifest for the evidence a scalar manifest cannot describe.

The revision's downgrade **refuses upfront** while any artifact row or any `artifact` /
`artifact_request` audit row exists: dropping the tables would discard every saved
definition and every payload a report cites, and the audit target types cannot be
narrowed while such a row names one. On a database that never used the capability the
downgrade removes every table, trigger and function it added.

## The five kinds

| Kind | Definition | Saved evidence |
| --- | --- | --- |
| `timeseries:v1` | A `SeriesQuery` from the typed query contract plus its presentation | Exact sparse equal-length times, timestamps, values, qualities and gap markers per series, per-series original/retained/excluded counts, descriptors, each series' run label and condition and each parsed source's retained SHA-256 as they stood at capture, missing-series reasons, quality filter, reduction algorithm and version, the consumed run revisions, the catalogue fingerprint and epoch at capture, and the plotted metrics' catalogue scopes |
| `response_table:v1` | A `TableQuery` over the prepared experiment matrix | The frozen `PreparedStudy` page with its complete cohort totals, factor columns, retained scalar cells and their execution, result and manifest pins |
| `kpi:v1` | One approved summary statistic of one response across the selected study cohort or per treatment, with optional block and role filters | The named values, their scope and unit, the cohort denominators and exclusions, and every contributing run's label, sample role and block as they stood at capture (a null role when the run had no planned unit), execution, result and retained manifest |
| `effects:v1` | One response of one experiment | The exact Effects outcome, the capture ID and its first cause, the analysis plan revision, convention and model versions, and inputs digest |
| `markdown:v1` | A sanitized declarative narrative AST | The same AST plus every citation resolved to an exact materialization and its frozen payload hash |

The first Save Evidence from an event-aligned comparison sends
`compare_capture` with the displayed run revisions, catalog fingerprint,
and the event rule and resolution for every run, including missing and untimed
matches. A create carrying this precondition prepares before publishing, including
when the request asks for async preparation. A changed pin returns
`409 compare_capture_inputs_changed` and the command creates no artifact or
version. Saving again starts from the current comparison.

Refreshes and new versions resolve anchors from the current inputs. Each
event-aligned materialization records the run revisions, catalog fingerprint,
rule and resolutions it used in `compare_capture` in its payload and manifest
selection. The capture uses the [comparison catalog pin](run-comparison.md#pinned-scientific-inputs-and-freshness).
The series payload and its descriptors record the catalog row fingerprint for report
publication. Earlier materializations retain their original decisions. Every publication
checks the usual artifact input fence.

The response table captures factor columns in the study's declared factor order. By
default, it uses planned conditions for the whole study if any run has a planned
condition, and recorded conditions otherwise. An explicit condition or column selection
takes precedence. The default row order compares factor levels in column order, using
numeric order for numeric levels and text order for categorical levels, then compares
block labels and run names. Missing levels and blocks sort after present values. A run
without a condition of the chosen kind has empty factor cells and sorts last. Run ID
breaks ties. An explicit sort takes precedence. The capture orders the entire selected
cohort before it takes the requested page when the cohort is complete.

There is no expression engine. `kpi:v1` names a statistic the prepared experiment summary
already computes (`run_count`, `minimum`, `median`, `maximum`, `mean`, `eligible_count`,
`candidate_count`, `below_range_count`, `within_range_count`, `above_range_count`) and
pins the scalars that produced it; it never evaluates a formula and never recomputes a
scalar. A named `block_label` selects one declared block. An unset `block_label` uses the
summary's whole-cohort statistics, including unblocked runs. The same scope applies to
the candidate count, eligible count and exclusions. Set `by_treatment` to capture one
value and eligible run count per complete combination of factor levels, in factor-level
order. The statistic uses the full selected cohort and the same condition source as the
response table. Blocks pool unless the spec names a block. Runs without a complete
assignment contribute no treatment value.
The arithmetic mean uses one eligible retained value per run, as the Results summary
does. See the [NIST handbook's measures of location](https://www.itl.nist.gov/div898/handbook/eda/section3/eda351.htm).
A within-range response supports range counts for these scopes. Table and KPI evidence
is read through the prepared experiment reader only. Neither
kind touches `measurements`, `measurements_raw`, `measurements_normalized` or
`assay_results`, which a SQL trap with a positive control asserts.

A KPI table shows each contributor's run and retained scalar, with copyable execution,
result and input manifest IDs under that run's provenance disclosure. A minimum or maximum
names every contributor whose exact retained scalar equals the stored statistic.

Saved table and KPI reads include `choice_evidence` beside the frozen payload. The read
gets the records from the retained scalar manifests pinned by the materialization. A table
counts response cells that show a value on its saved page. A KPI counts the retained
scalars listed as contributors and marks the headline when any contributor used a
non-default choice.
Each distinct key, value and origin has a count of the displayed values that used it.
Marked values carry `non_default_choices` keys and indices into that list, keyed by
retained result ID. The marker shows the register label and recorded origin. The Choices
disclosure lists the records and their counts, including the count of values with choices
not recorded. Those values come from manifests written before resolver version 11 and
have no marker. The records stay tied to the captured inputs after a recompute. Refresh
uses the pins of the new capture.

Effects loads the selected response and its home cohort through the live Effects reader
in a scientific snapshot. It fits the loaded inputs after that transaction closes,
including when a template renders Effects. It saves both a fit and a refused fit.
A withheld outcome answers `409 artifact_effects_results_not_current`. The response's
results must be current before the command can save evidence. Preview returns the
outcome without capture provenance. On publication the command writes or reuses the
[Effects capture](study-planning.md#effects-captures) in the same transaction as the
evidence. A new capture has cause `artifact`. Reuse preserves the first cause,
including `completion` or `plan_revision`. The capture edge pins the same response,
experiment and workspace as the capture. Downgrade refuses while an Effects artifact
or an artifact-caused capture exists.

The narrative AST is a closed discriminated union: headings (levels 1–4), paragraphs,
ordered and unordered lists, and the inline nodes text, emphasis, inline code and
citation. There is no node for raw HTML, an image, a link, a URL, an embed, a callback or
an expression, and every node forbids extra keys, so raw markup, a remote asset, an
`onclick` attribute and an `href` are all refused structurally rather than stripped by a
filter. A narrative is at most 16 KiB of canonical UTF-8. A citation names a
materialization the caller can read; an unknown or foreign one is a generic 404, and at
publication it becomes a `materialization` dependency edge carrying the cited payload
hash. A citation is an explicit materialization identity; [boards](boards.md) binds
that identity to a same-board evidence key.

## Canonical JSON and the backend-owned hashes (2026-09-06)

One profile, `artifact-canonical-json-1` (`ARTIFACT_V1` in `app/core/digests.py`): UTF-8,
sorted object keys, stable array order, literal Unicode, finite numbers only, negative
zero normalized to zero, string keys only, and an explicit schema version inside every
document. Non-finite numbers and unsupported types are refused rather than encoded.

A magnitude of 1e16 or more is written in plain digits rather than Python's exponent
form. PostgreSQL parses a JSON number into a `numeric` and hands the payload back
expanded, so `1e+20` would return as `100000000000000000000`; both spell one quantity,
and the plain digits are the canonical spelling, so a stored payload rehashes to exactly
the `payload_hash` it was published under.

The backend owns four digests, all computed from those bytes:

- `definition_hash` covers the kind, the title and the complete normalized specification.
- `presentation_hash` covers the renderer profile and the display-only part of the
  definition.
- `input_vector_hash` covers the ordered frozen input identities, including every
  response cell that had no result at capture, and is also the manifest's `root_sha256`.
- `payload_hash` covers the exact rendered evidence, including its frozen labels and
  warnings.

`dedup_key` is the digest of definition, inputs, presentation and `payload_hash`
together, so equal keys always mean equal content: a rebuild never returns saved content
for values that have changed, whatever the input identities fail to cover. It is the
**semantic** reuse identity and is deliberately distinct from transport idempotency: two
different requests that mean the same evidence reuse one materialization, while one
request replayed after a lost response returns its original receipt. A client never
hashes reserialized floats and calls the result a scientific identity. This profile is
additive: it does not alter the retained scalar digests or the command receipt's own
request hash.

Payloads are validated on read as well as write, over the canonical bytes, because the
closed payload schemas are strict and a stored UUID or timestamp is a JSON string. A
payload that no longer validates, or that names an unknown renderer profile or payload
build, is reported as `render_state=unsupported` and is still returned exactly as stored.
A `kpi:v1` payload frozen before its contributors carried a run label, sample role and
block has none of the three. It stays supported under `artifact-payload-1`, re-serializes
to its stored hash, and the renderer names each such contributor by its run ID.
An unset `block_label` with no `all_blocks` field identifies a KPI captured over
unblocked runs. It keeps its original value, denominators, exclusions and contributors.
Refreshing that definition captures the whole selected cohort and records `all_blocks: true`.

Time series capture each plotted run's condition key, label and level order when it has
assignments. Compare and capture order factors by name in UTF-16 code unit order. Each
factor uses its planned value when present and its recorded value otherwise. A capture records
each plotted run's key in `selection.run_condition_keys`, with `null` for a plotted run without
conditions.
A capture without `run_condition_keys` keeps the study context rule.
Numeric factor labels omit the unit for dimensionless values.
Board and report charts use Compare's condition colors and replicate dashes,
group their legend by condition, and give extra series of a run the next unused dash of
its color on that chart. Conditionless time series use palette slots in captured series
order with a new dash when the palette wraps.

Shared fixtures live in `docs/contracts/fixtures/artifact-payloads/`. They include a
current supported example per kind, a time series with frozen conditions, and a series
carrying every reason a discovered series can be missing. The current KPI example
covers all blocks. Two historical KPI fixtures cover unblocked runs, one with
contributor labels and one without. Refused examples cover unequal sparse lengths,
unordered times, miscounted points, an unsupported schema version, raw HTML, a remote
asset and a callback attribute.

## Freshness is three independent axes (2026-09-06)

- `data_state` is `fresh`, `stale` or `unavailable`. It compares the frozen edges to the
  current identities: a run's `data_revision`, an experiment's `context_revision`, a cited
  artifact's state and the plotted metrics' catalogue scopes. A time series pins a scope
  digest per plotted metric on its run edges. The digest covers the metric row, the
  conversion trees of its default, source and plotted units, aliases and competing
  claims to their symbol keys, and the metric's species and their parts. A changed
  digest or a missing metric is `catalogue_changed`. Run edges captured with only an
  epoch keep comparing the epoch until recapture. Experiment edges compare context
  revisions. For a time series with condition pins,
  `condition_changed` compares each plotted run's frozen condition key with the key it
  would use now. Edits to unplotted runs or to assignments outside the chart's condition
  keys leave it fresh. Tables, KPIs and Effects get their catalogue freshness from the cells.
  A response cell is judged
  by `stale_reasons` (`services/response_dependencies.py`), the function the experiment
  matrix uses, so the artifact is stale exactly when a cell it shows is: `spec_changed`,
  `method_changed`, `resolver_changed`, `run_changed`, `catalogue_changed` or
  `plan_changed`. Every displayed cell is judged, computed or empty. So is the cell a
  response value filter or response sort reads on every candidate run, displayed or
  not, because a first or new result there changes which runs the page shows. A computed cell is
  a `response_result` edge; a cell with no result has no execution to pin and is named
  in the manifest's `selection.uncomputed_cells`. A cell whose current result is not the
  pinned one, or that now has a first result, is `result_changed`. Effects pins the
  cells its outcome read, the experiment context and the capture. When the experiment's
  current analysis plan revision differs from the captured revision, freshness includes
  `analysis_plan_changed`. Archival makes
  it `unavailable`: an archived run or experiment, a retired response, or a narrative whose
  cited evidence belongs to an archived artifact (`citation_removed`, the same sense in
  which a retired response is `source_removed`) blocks live refresh while the historical
  payload stays readable to an authorized member.
- `definition_state` is `current` or `older_version`, by comparing the materialization's
  version to the artifact's head version.
- `render_state` is `supported` or `unsupported`, from the renderer profile, the payload
  build and read-time payload validation. Renderer compatibility is not a scientific
  input change.

Current-state reads look up the pinned runs, experiments, plotted assignments, response
versions and result pointers by identity. A time series manifest records the source and
plotted unit IDs by metric so the reader can recheck each pinned scope once per read.
Response cells recheck their catalogue digest after an epoch change. No read scans an
observation table, fits Effects, queues work or refreshes evidence.

Reasons are reported only after the complete dependency chain is authorized, and that
authorization is relational rather than a second pass of visibility calls. Every edge
reaches its manifest on `(manifest_id, workspace_id)` and its domain row on a composite
key that carries the same `workspace_id`, so an edge naming a run, acquisition, source,
experiment, response spec version, Effects capture or cited materialization outside its
manifest's workspace is
unrepresentable — the insert is refused by the foreign key, not by a service check. A
read resolves the artifact in the caller's active workspace first, so the pinned identity
set it then compares is already inside that workspace. A caller in another workspace gets
the generic 404 with no payload, hash or freshness reason, which
`test_a_dependency_edge_cannot_reach_outside_its_manifest_workspace` and
`test_another_workspace_reads_no_evidence_and_no_freshness_reason` assert directly.

## Command shape (2026-09-06)

Every mutation is one scoped command with a receipt.

1. Resolve current authorization and visibility; refuse an archived artifact.
2. Take one shared interactive preparation slot (`app/api/admission.py`), the same
   allowance the typed queries and the response preview contend for.
3. Look up the command's receipt under its own gates (`run_prepared_command` in
   `app/api/command_routes.py`): live workspace authority, visibility, capability gate.
   A committed key is answered from its receipt here and nothing is prepared, so the
   repeat of a committed command is never refused by a preparation.
4. Prepare in its own short read-only scientific snapshot, holding no publication lock,
   through the same bounded services and the same budgets an interactive query uses.
5. Close the snapshot and release the slot, both before the command transaction opens.
   The request session's own read is rolled back before preparation starts, so the
   snapshot and the command transaction never overlap.
6. Enter `execute_command`: command-key advisory lock, live workspace authority,
   visibility, capability gate, then receipt replay.
7. Only on first execution: assert `If-Match` against the artifact's current revision,
   re-read the frozen input vector under share locks taken in canonical identity order —
   the pinned experiments and the plotted runs' current home studies, then the pinned runs,
   then each pinned response with its newest spec version, and last the single-row catalogue
   epoch — and refuse a changed vector
   with `409 inputs_changed`, publishing nothing. Experiments are locked before runs, which
   is the order `edit_reference` and `admit_recompute` already take them, so an artifact
   command and a membership edit queue behind each other instead of deadlocking.
   Every mutable identity the comparison reads is locked, so nothing it approved can be
   retired, re-specified or re-catalogued between the fence and the commit. A response
   cell is fenced on its judgement, not on being fresh: the fence refuses a cell whose
   result or stale reasons differ from the prepared ones, and publishes over a cell the
   matrix already shows as stale; that evidence then reads `stale` itself. The result
   pointers and the active plan are read without a lock, so one that moves after the
   fence shows on the next freshness read. A cited
   materialization is the one exception and is read without a lock: it is an immutable
   row pinned by its payload digest, so archiving the artifact that owns it removes no
   evidence and never refuses publication. A narrative may cite already-archived
   evidence; readers see that on the freshness axis as `citation_removed`.
8. Insert or reuse the immutable manifest, edges and materialization, advance the heads,
   stage the strict audit row and commit with the receipt.

The precondition is asserted inside the handler, not before the command, so a replay that
arrives with the caller's original — and by then stale — `If-Match` still returns the
committed receipt rather than a 412. Mutation responses are reference-only receipts;
fresh state is read separately. A refresh whose evidence is semantically identical reuses
the existing materialization instead of inserting a duplicate.

## Routes (2026-09-06)

| Route | Role | Notes |
| --- | --- | --- |
| `GET /api/artifact-kinds` | authenticated | Code-owned schema discovery; see the deviation recorded below |
| `POST /api/artifacts/preview` | viewer | Bounded ephemeral evidence for an unsaved definition; creates no artifact, version, materialization or domain row |
| `GET /api/artifacts`, `GET /api/artifacts/{id}` | viewer | Default 25, max 100, stable scoped cursors; the listing filters on `state`, `kind`, `freshness`, and `search` (a literal, case-insensitive title substring). Its cursor belongs to the exact selection that minted it |
| `POST /api/artifacts` | technician | 201 with a `Location` header |
| `GET`/`POST /api/artifacts/{id}/versions` | viewer / technician | `If-Match` required on the command |
| `POST /api/artifacts/{id}/refresh`, `/archive` | technician | `If-Match` required |
| `GET /api/artifact-materializations/{id}` | viewer | Exact saved evidence after the complete owning chain is authorized |
| `GET /api/artifact-materialization-requests`, `/{id}` | viewer | Durable async request rediscovery |
| `POST /api/artifact-materialization-requests/{id}/cancel` | technician | Cancellation is a command with its own receipt |

Every response is `private, no-store`, including refusals. Hidden, foreign and absent
identities are a generic `404 {"code": "not_found"}` that never echoes the requested ID.
A list cursor is bound to the listing scope that minted it — workspace, filter and parent
— and a cursor presented to another listing is `422 invalid_cursor`.

The commands are gated by the `artifacts` capability, which is default-off. Reads and
preview are available without it. `artifacts.read` and `artifacts.preview` are projected
in the session capability discovery alongside the five gated operations.

**Catalogue route classification (2026-09-06).** `GET /artifact-kinds` is
`authenticated` and classified `global` / `authenticated_global`. The response is
code-owned JSON Schema, identical for every caller, and carries no workspace row or
private identity. It does not require workspace context. Every other artifact route
uses the role listed above.

## Storage accounting is deferred (2026-09-06)

Accumulated payload storage is not charged against `ScientificStorageBudget`
(accepted 2026-09-06). Measured workspace and volume admission for those payloads
remains deferred to the [retained-storage operator contract](../ops/retained-storage.md).
The enforced ceilings are per-object: a payload is at most 5 MiB with a database check
on both the byte count and the encoded JSONB, a specification or async intent at most
256 KiB, a narrative at most 16 KiB, and every preparation runs under the same interactive
budgets and the same shared admission pool an interactive query does. What it does not do
is charge accumulated JSONB growth against `ScientificStorageBudget`, because a quota
invented here would be a second, unreviewed allowance beside the operator's.

So that the gap is visible rather than silent, `LedgerTotals` in the retained-storage
measurement now reports `artifact_payload_count` and `artifact_payload_bytes` for both the
volume and the workspace, from two aggregates beside the existing ledger counts. The
operator sees the growth; it is measurement, not admission accounting.

## Typed asynchronous materialization (2026-11-16)

`preparation: "async"` on create, version or refresh records the intended definition
instead of preparing it. The command writes two rows with one id on its own transaction:
a job of kind `artifact_materialization` ([jobs](jobs.md)) and the request, which is the
job's subject. The request stores the exact normalized definition, the version it may
publish evidence for and the head materialization the caller observed. The job stores
the state, the attempt count, the cancellation, the failure code, the initiating
credential identity (never a bearer secret) and the receipt that admitted it. The request
references its job, so neither exists without the other, and a command that rolls back
leaves neither.

Only a kind whose catalogue entry says `supports_async_preparation` accepts it.
`markdown:v1` and `effects:v1` prepare inline and answer
`409 artifact_async_preparation_unsupported`.

An async **create** without a Compare capture precondition inserts the artifact and
its first definition immediately, so `head_version_id` names a version that has no
evidence yet while `head_materialization_id` is null. That is the shape the counters
check requires, and a client reading such an artifact sees a head definition with
no head materialization until the request succeeds.

An async version inserts its definition but does **not** advance the head. Publication
advances the head version, the head materialization and the artifact's title together,
under the composite foreign key that requires the first two to match, so a completion that
arrives after a newer head exists installs nothing. Success can only name a materialization
of exactly `target_version_id`, which the database enforces.

**What the database keeps.** The job's `dedupe_key` is the target version, so a version
has at most one `queued` or `running` request; a second answers
`409 artifact_materialization_in_flight`. A request is never deleted, only its
`materialization_id` is ever written, and it is written once. A deferred constraint
trigger on both tables requires at commit that the job is `succeeded` exactly when the
request names its materialization. Pending control state is never presented as a
successful materialization.

**The public shape.** The request routes read `state`, `attempt_count`, `failure_code`,
`cancel_requested_at` and `finished_at` from the job. `control_revision` is the job's
revision plus one, and `etag` is `"artifact_request:<id>:<control_revision>"`. The cancel
route follows the [shared job rule](jobs.md#cancellation). The codes `worker_stopped` and
`busy_contention` retry, as a lapsed lease does, within three attempts and with no delay.
A stop signal alone never cancels a request.

**One shared allowance.** A claim takes a slot from the same
`scientific_preparation_admissions` pool the typed queries, the response preview and the
artifact preview take, charged to the request's own principal, and the admission names
the job. There is no private per-workspace ceiling beside it: a principal already holding
its two concurrent preparations leaves its requests queued, and a materialization in
flight is visible to the next interactive query as an occupied slot. The claim looks at
the workspace's 16 oldest due requests for one whose principal has room. The slot is
given back in the transaction that frees the job's slot: when the claim ends, or, when a
backend is still registered, once the reaper has confirmed that backend absent. Such an
admission counts past its own expiry.

**Publication.** One transaction locks the job, then the request, then the artifact. It
refuses a claim that lost its lease, whose lease or wall deadline ran out or whose
cancellation was requested, reauthorizes the initiating credential under those locks,
requires the head the request observed to still be the current head, re-fences the input
vector, inserts the evidence, ends the job `succeeded` and re-checks the credential's
expiry immediately before the commit. Only a refused authorization is
`authority_revoked`; a lock timeout or a lost connection is `busy_contention` and is
retried. The strict audit row of the publication carries the claim's lease token as its
idempotency key.

**The worker.** The kind's loop, its heartbeat, the worker stop and the reaper are the
ones every job kind has ([jobs](jobs.md), "The worker loop"). The preparation snapshot
registers its database backend on the job by PID, start time and application name
(`fermplot-artifact-science:<lease token>`). A snapshot statement the reaper cancels, or a
backend it terminates, once the claim's SQL deadline has passed fails the request with
`sql_deadline_exceeded` on that attempt. Every move the worker makes on a request
(to `queued`, `failed` or `cancelled`) stages a strict `artifact_request` audit row by
`job-worker` with the state before and after and the code the claim ended with. These rows
and the publication's carry `request_id` `worker:<job id>` and the job's `principal_id` and
`receipt_id`: the principal and the command receipt that queued it.

## What a listed artifact covers (2026-10-10)

Every artifact read carries `scope`, counted from its head definition: `run_count`,
`metric_count`, `response_count` and `citation_count`. A count is `null` where the
definition names none explicitly — a series that reads every metric of its runs, a table
over every run or response of its experiment, a narrative without citations, or a kind the
axis does not apply to. `scope` itself is `null` for an artifact without a definition.
The listing reads every head definition of a page in one statement.

## Choosing a series' acquisitions (2026-10-11)

A `timeseries:v1` definition may narrow its runs to named acquisitions. The form lists
them per selected run from a run-scoped read that needs no experiment:

| Route | Role | Notes |
| --- | --- | --- |
| `GET /api/runs/{run_id}/acquisitions` | viewer | Metadata only: identity, source kind, native origin and the instrument, channel and replicate labels. Filters on `source_kind` and `search` (labels); pages with `limit` 1–200 (default 50) and `offset`, or resolves an ordered `ids` selection |

A run outside the active workspace, or an `ids` entry that is not one of the run's
acquisitions, is a generic `404 {"code": "not_found"}`. The response is `private,
no-store` and is refused with `413 response_input_metadata_too_large` before rows are
read when it would exceed 256 KiB, the same bound as the experiment-scoped acquisition
discovery it shares its query with.

## One encoder and SHA-256 primitive for every stored digest (2026-10-22)

`app/core/digests.py` is the only canonical JSON encoder and SHA-256 primitive in the
backend, and it imports only the standard library. Every profile sorts object keys and
keeps array order; each is frozen because changing one changes every digest stored
under it. New identities use `ARTIFACT_V1`; the other six reproduce digests that were
stored before this module existed, byte for byte.

| Profile | Spelling | Digests stored under it |
| --- | --- | --- |
| `ARTIFACT_V1` | `artifact-canonical-json-1` above | artifact definition, presentation, payload, input-vector and dedup hashes; publication manifest hash; artifact request digest; starter template hash; prepared experiment treatment ids |
| `ASCII_COMPACT` | escaped non-ASCII, `,` `:`, NaN spelled out, no fallback | corpus entry and corpus fingerprints; series ids; scientific dataset fingerprint; response job request hash |
| `ASCII_COMPACT_STR` | as `ASCII_COMPACT`, unknown types as `str` | command receipt `request_hash`; scientific catalogue and unit evidence fingerprints; experiment change digest |
| `ASCII_COMPACT_FINITE` | as `ASCII_COMPACT`, NaN and infinities refused | retained lines, root and context digests; preview input and context digests; response spec digest; readiness evidence digest; retained storage `document_digest`; response history input digest |
| `ASCII_COMPACT_FINITE_STR` | finite, unknown types as `str` | catalogue snapshot `catalogue_digest` and pilot `plan_digest` |
| `ASCII_SPACED` | escaped non-ASCII, `, ` `: `, NaN spelled out, no fallback | capability `schema_digest`; curation remap fingerprint; canonical-unit adoption hashes; experiment completion snapshot digest; MCP draft command identity; corpus source identity file |
| `UTF8_COMPACT` | literal UTF-8, `,` `:`, NaN spelled out, no fallback | AMBR station `options_text` |

A caller's own value mapping (readiness evidence, experiment context values, a model's JSON
dump) runs before encoding and stays with the caller. `sha256_hex` hashes bytes,
`Sha256Stream` hashes content read in chunks, `short_fingerprint` is the first 16
hex characters, and `signed_lock_key` is the one PostgreSQL advisory lock key
derivation. Stored delegated secret hashes use 64 hex characters.

Two checks hold the boundary, and each allowlist only shrinks:

- The import-linter contract `only app.core.digests hashes` (`backend/.importlinter`)
  refuses any import of `hashlib` from the `app` package except by `app/core/digests.py`
  and `app/core/csv_processor.py` (SHA-1 column-name suffixes that name stored
  columns).
- Ruff's `banned-api` rule (`TID251`, `backend/pyproject.toml`) refuses `hashlib` and
  `json.dumps` in `app/` and `scripts/` outside the exceptions below. Ruff
  cannot exempt a file from one banned name and not the other, so a file listed for
  `json.dumps` is exempt from both there; under `app/` the import-linter contract still
  refuses `hashlib`, and the listed `scripts/` files are checked for neither.
  `json.dumps` is banned whole because the rule cannot see `sort_keys`; the listed files
  encode display, report, transport or size-bound JSON and hash none of it.
  `alembic/**` (merged revisions are never edited) and `tests/**` (tests compute
  expected digests independently of the code under test) are exempt from both names.

The ruff allowlist, by reason:

- The encoder and the column-name hash: `app/core/digests.py`, `app/core/csv_processor.py`.
- Operator reports and command output: `app/db/adapt_demo_studies.py`,
  `app/db/adopt_canonical_units.py`, `app/db/operator_database.py`,
  `app/db/pilot_catalogue.py`, `app/db/rate_activation.py`, `app/db/retained_reconcile.py`,
  `app/db/retained_storage.py`,
  `app/db/scientific_readiness.py`, `app/db/seed_demo_corpus.py`,
  `app/db/test_database.py`, and every listed file under `scripts/`
  (`performance/audit_contention.py`, `performance/database_delta.py`,
  `synth_data/select_demo_corpus.py`,
  `synth_data/simulator.py`, `synth_data/studies/sidecar.py`,
  `synth_data/truth_writer.py`, `synth_data/visual_qa.py`).
- Export and report files: `app/api/endpoints/experiment_export.py`,
  `app/services/experiment_export.py`, `app/services/run_export.py`, `app/mcp/guide.py`.
- JSON-safe copies, re-validation of stored JSON and size bounds:
  `app/api/endpoints/experiment_lifecycle.py`, `app/api/endpoints/experiment_responses.py`,
  `app/services/audit.py`, `app/services/experiment_context.py`,
  `app/services/experiment_design.py`, `app/services/experiments.py`,
  `app/services/pilot_catalogue_plans.py`, `app/services/prepared_study.py`,
  `app/services/response_history.py`, `app/services/response_input_discovery.py`,
  `app/services/response_preview.py`, `app/services/retained_execution.py`,
  `app/workers/response_control.py`. Two calls in `app/services/prepared_cells.py`
  have line-level exceptions for re-validating retained JSON.
- HTTP transport: `app/mcp/client.py`, `app/mcp/refusals.py`.
- Log lines and spreadsheet cells: `app/core/performance.py`, `app/services/csv_safety.py`.
