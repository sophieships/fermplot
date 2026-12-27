# Artifacts, boards, templates, and report editions

Immutability, canonical hashing, freshness tracking, citation pinning, and human-reviewed publication for saved scientific evidence.

## Immutable artifacts

An **artifact** (`artifacts`) is a workspace-owned identity with immutable `artifact_versions` (definitions), `artifact_input_manifests` + `artifact_dependencies` (frozen input edges), and `artifact_materializations` (frozen rendered payloads, `≤ 5 MiB`). Archiving an artifact forbids further edits (`409 artifact_archived`) without deleting saved evidence.

Five closed artifact kinds exist:

- **`timeseries:v1`:** saved `SeriesQuery` overlay with descriptors, sparse series arrays, counts, run labels/conditions, source SHA-256 hashes, and plotted metric catalog scopes. Reads and refreshes preserve an empty `metric_ids` list in stored definitions. New definitions require at least one ID when they specify a metric list. When editing a saved empty list, choose a metric before saving a new version. Leaving the picker empty would change the selection to all metrics.
- **`response_table:v1`:** frozen `PreparedStudy` matrix page with cohort totals, factor columns, and pinned retained scalar results.
- **`kpi:v1`:** single descriptive statistic over a prepared response cohort (`run_count`, `minimum`, `median`, `maximum`, `mean`, `eligible_count`, `candidate_count`, or range count), optional `by_treatment`.
- **`effects:v1`:** frozen Effects fit or refusal for one active response.
- **`markdown:v1`:** structured heading/paragraph/list narrative with explicit `citation` nodes pinning exact `materialization_id` and payload hashes.

### Check a result

A workspace viewer can post a saved materialization ID or an experiment ID and a version 1
draft string to `POST /api/artifacts/review`. Delegated credentials cannot call this route.
The draft contains a question, author intent, text and citations, selection records and two
fixed requests. Its optional replicate declarations describe what the author saw. They do
not set the study design. The server accepts up to 256 KiB of draft JSON.

A draft must pin `selection.condition_kind` to `planned`. Without an explicit selection,
`Study.compare` accepts a matrix with planned assignments. It refuses recorded selections
and matrices without planned assignments. Rebuild older drafts that lack this field.
Draft parsing errors return `422 invalid_review_draft`. Feedback can name a recognized
field or explain a selection or citation error without quoting draft content.

Effects always uses the planned design. Review reads a saved treatment statistic's original
condition source from its frozen selection, even when missing runs prevent replay.
A recorded or unknown original source prevents review in either scope. Saved evidence
offers review only for a complete cohort and, for a treatment statistic, a planned source.
A current selection without planned conditions also returns `409 review_conditions_unsupported`.

The refusal sets `detail.can_preview_whole` to true only when the original source was planned and the
whole current study still has planned conditions. The reviewer can then explicitly request
`whole_current`. The Results summary supports recorded conditions separately.

One read-only snapshot supplies the treatment statistic and the inputs to Effects. A saved
statistic keeps its block and role limits. The fit uses the whole current study.

When run membership differs, the default preview keeps the original selection for the statistic and
omits the fit. Missing runs prevent replay. In that case the review identifies the current
study's condition source. An explicit `whole_current` request previews today's membership
separately.

A draft carries no original computed values. For a planned categorical design with one
version per factor, the draft records immutable factor version IDs in export order. Each citation pairs its levels
with those IDs and must identify exactly one treatment in the requested result, regardless
of factor order. Missing or ambiguous mappings display “Unresolved.”

Saved means carry version IDs on each treatment. The Effects manifest and the current
review map each fitted factor name to the planned version pinned by its fitted runs.
If those runs use different versions of a factor, the mapping omits that factor and the
fit cannot be matched. The value change badge compares displayed means or estimates
only for unique matches on the same versions and categorical levels. Numerically coded
Effects factors must also match on the fitted center and its unit. A review creates no
saved evidence.

For a run present in both a saved and a current Effects fit, review compares the sets
of runs in its fitted unit. A change identifies the saved members. The fit alone cannot
establish a prior replicate declaration.

Response history opens a separate live read. It compares the draft or saved execution
(`original_analysis_run_id`) with the execution seen during review (`analysis_run_id`),
even when newer executions exist or values match. When both IDs match or the source lacks
a pin, it compares the reviewed execution with the latest one if newer. History waits
until the authorized run and response pages have returned both executions before comparing.
If an execution is missing, the reviewer can choose another pair from the returned history.

### Canonical JSON and freshness

All new digests use `ARTIFACT_V1` (`artifact-canonical-json-1` in `backend/app/core/digests.py`): UTF-8, sorted keys, preserved array order, finite numbers only, `-0.0` normalized to `0`, and embedded schema version.

Freshness reports three independent axes computed from dependency edges without scanning observation tables:

- **`data_state`** (`fresh`, `stale`, `unavailable`): compares frozen edges against current `runs.data_revision`, archived runs, `experiments.context_revision`, response results, cited artifacts, and plotted metric catalog scopes.
- **`definition_state`** (`current`, `newer`): compares the pinned version against the artifact's head version.
- **`evidence_state`** (`current`, `newer`): compares the pinned materialization against the artifact's head materialization.

For `effects:v1`, a different analysis plan revision gives `analysis_plan_changed`.
A fit or refusal with an input digest also pins the [Effects model version](study-effects.md).
A different version for that design gives `method_changed` and makes the evidence stale.
Independent designs, including screening fits, and split plots have separate versions.
Either a factor stratum or a whole-plot label on an active treatment or control unit
outside validation selects the split-plot version, even if the design is incomplete.
A design refusal without an input digest precedes model evaluation and can reuse its
first capture across model versions.

An Effects artifact pins the results that its input digest covers:

- The saved response's cell on every fitted run and every confirmation run it compares.
- Every limited response's cell on the fitted runs when a [candidate search](study-effects.md#response-surfaces-predictions-and-confirmation-runs)
  reports limit verdicts or refuses under `constrain_candidates`. The limited response's
  confirmation results cannot change the search, so they are not pinned.

Each pinned cell records its result or the absence of one, so a first or replacement result
gives `result_changed`. This includes a limited response whose fit is refused or withheld,
because a later result can make a setting feasible. If a pinned limited cell is already
stale, the saved refusal is stale too. A fit that never searches pins only its own response.
Examples are a full quadratic with only categorical factors and an `exploratory_model`
refusal, which lists limited responses for manual checks.

The manifest also pins which home runs were archived at capture. The outcome excludes and
counts those runs, so the pin covers the whole study and not only the fitted runs. Archiving
another run gives `run_archived`. Restoring a pinned one gives `context_changed`. Either makes
the evidence stale and not unavailable, because a refresh can fit the runs that remain. A
reference run is outside the study, so archiving it changes nothing.

Reads, board and report status and the publication fence all apply this comparison. The fence
locks the study's runs, so a run archived or restored after preparation refuses the save. A
manifest without an archive pin cannot rule out a restoration. It stays stale with
`context_changed` until refresh, even for a refusal without a model digest. A saved empty
archive list distinguishes a verified active cohort from that missing pin.

The digest and result pins above start with independent model version 40 and split-plot
version 38. Refusals saved under earlier independent versions lack the limited response
pins. The version difference makes earlier outcomes stale with `method_changed`, and refresh
saves the complete pins.

Review reports the change alongside the current outcome. Refresh saves the new outcome
separately. The original capture, saved payload and published editions keep their original
values and versions.

Creating, versioning, or refreshing an artifact requires an explicit command. Reads never enqueue work.

The server queues an `artifact_materialization` job for `timeseries:v1`, `response_table:v1`, and `kpi:v1` unless the command carries a Compare capture or uses a delegated credential. Background commands return `202` with a request receipt. The server prepares the remaining requests inline and returns an artifact receipt. `POST /api/artifacts/{artifact_id}/refresh` takes no body.

In a saved `timeseries:v1` chart, `original_point_count` counts eligible points after selection and
quality filtering. The difference from `retained_point_count` counts only points omitted by
[downsampling](run-data.md#series-selection-quality-and-reduction).

## Editable boards and narrative citations

A **board** (`boards`, `board_items`, `board_citations`) holds ordered layout and citation pins — never scientific payloads. Boards are never nested (`no composite items`), are edited by full-document `PUT` with `If-Match` (`record_revision`), and refuse all child writes once archived (database triggers enforce immutability).

- **Bindings:** each item binds either `current` (follows artifact head) or `pinned` (permanently pins one materialization). Items carry `PublicationLayout` (`width: full | half`, `page_break_before: bool`). Removing a board item deletes only the placement row; the underlying artifact graph remains `ON DELETE RESTRICT`.
- **Archived artifacts:** new placement of an archived artifact is refused (`409 artifact_archived`). An already-placed artifact stays on the board when archived so existing citations remain inspectable, but blocks publication until removed and rebound.
- **Double-pinned narrative citations:** a `markdown:v1` item freezes cited `(materialization_id, payload_hash)` in its payload and records matching `board_citations` to same-board items (`422 board_citation_mismatch` on disagreement). Refreshing a chart never silently rebinds narrative citations; citations pointing to an older materialization report `state: older` until the author publishes a new narrative version and updates the board.

## Code-owned starter templates

Starter templates (`run-comparison:v2`, `study-response-review:v4`, `study-review-document:v2`) are immutable code-owned declarative definitions with typed slots and no hardcoded workspace IDs. Preview (`POST /api/templates/{key}/preview`) and atomic all-or-nothing instantiation (`POST /api/templates/{key}/instantiate`) charge one aggregate budget across all generated items against the interactive query ceilings and one shared preparation slot. Generated items record frozen template provenance (`origin: template` → `detached` one-way).

## Immutable report editions

`POST /api/boards/{board_id}/publish` (human scientist session only — `403 human_publisher_required` for delegated credentials; gated by `reports` capability) freezes a board into an immutable `report_publications` edition. Database triggers forbid `UPDATE`, `DELETE`, and `TRUNCATE` on edition tables; corrections publish a new edition.

The publication dialog binds confirmation to the board ETag and each `(item_key, materialization_id)` pair. The dialog opens the preview of every materialization replaced across refetches and marks those items until confirmation, even when displayed values are unchanged. After an uncertain response, retry sends the original request, ETag and idempotency key even if the board changed or the dialog closed and reopened.

The dialog shows the title from the publication review and opens previews for items that follow the artifact head. If the server refuses a changed board, definition, pin, or input, the publisher must reload the review and confirm again.

Publication requires `Idempotency-Key`, board `If-Match`, exact match to all current board item pins and citations, and all four explicit boolean acknowledgements (`narrative`, `sources_and_quality`, `warnings`, `pins`). Inside the command lock order (board advisory → artifacts → input-vector fence → catalog epoch), publication verifies:

- all pinned artifacts are unarchived, at head definition, and non-empty (`timeseries` has points, `kpi` has eligible results);
- every narrative citation resolves to the exact pinned materialization on the board (`409 publication_citation_unresolved`);
- aggregate budgets hold (`≤ 24` chart panels, `≤ 96,000` retained points, `≤ 16 MiB` frozen payload, `≤ 1,024` distinct source pins; `413 publication_too_large`);
- all items agree on consumed revisions and metric catalog scopes (`409 publication_items_incoherent`) and are fresh (`409 publication_inputs_changed`);
- all source pins carry verified digests (`409 publication_source_unverified` otherwise).

A response table contributes the original uploads from its pinned input manifests to the edition’s source list. A table published alone keeps the same upload IDs and SHA-256 digests as one published alongside a chart or KPI.

Reads (`GET /api/report-publications/{id}`) return the frozen `PublicationManifest` (verified against `manifest_hash`, ETag `"report_publication:<id>:1"`) alongside a separate live `source_status` (`current`, `newer`, `unavailable`) without altering the edition.
