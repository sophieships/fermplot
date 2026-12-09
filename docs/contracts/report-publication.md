# Report publication

Locked decisions for publishing a board as an immutable edition and for the
Reports read API. Related contracts: [immutable artifacts](artifacts.md),
[typed scientific queries](scientific-queries.md),
[scientific response jobs](scientific-response-jobs.md),
[workspace ownership](workspace-ownership.md).

## What an edition is (2026-09-06)

Revision `report_publication_20260906_01` adds three tables. `report_publications` is one
edition: the board it was published from and the board revision the publisher asserted,
an edition ordinal per board, the frozen manifest with its canonical byte length and
SHA-256, the budgets it was accepted under, the catalogue epoch fenced at publication,
the four acknowledgements, the publisher and the command receipt.
`report_publication_items` is the ordered pin set: for every item the stable key, the
exact artifact, version and materialization, the frozen input manifest, the four
digests, caption and layout. `report_publication_citations` is every narrative citation
resolved to the evidence item it names within the same edition.

Pins are relational, not advisory.

- An item pin reaches the artifact graph through
  `artifact_materializations (id, version_id, artifact_id, workspace_id)`, so an edition
  can never name a materialization of another artifact or of a definition it did not
  pin, and through `artifacts (id, workspace_id, kind)` so the frozen kind is the
  artifact's.
- A citation pin names its narrative item and its evidence item by key, and its
  `(publication_id, evidence_item_key, cited_materialization_id)` must exist as an item
  pin of the same edition: a citation can only name the materialization the cited item
  actually pinned. The same row also reaches the materialization chain directly.
- Every reference is `ON DELETE RESTRICT`. A pinned materialization, version, artifact
  or input manifest cannot be removed while an edition cites it, and the artifact graph
  in turn keeps every run, acquisition, source and execution the edition consumed.
- Triggers refuse every `UPDATE`, `DELETE` and `TRUNCATE` on all three tables. There is
  no archive state: an edition that is wrong is superseded by the next edition.
- A check constraint admits only a human publisher: `principal_type = 'user'` with a
  session credential or the registered development identity. A service principal's API
  key cannot satisfy it even where the route is reachable.
- The four acknowledgements are columns each checked `= true`; an unacknowledged review
  is unrepresentable.

The edition has a same-workspace board foreign key, and publication compares
`If-Match` with the live `boards.record_revision`. The locked board supplies the
reviewed source; a board share lock and edition advisory lock serialize publication
as specified in the live board integration amendment below.

## The frozen manifest (2026-09-06)

`PublicationManifest` in `app/schemas/report_publication.py` is the exact document an
edition renders. It is closed and self-checking on read as well as on write: every item's frozen payload must
hash to the item's `payload_hash`, every item's consumed runs and experiment context
must agree with the shared `evidence`, the accepted `counts` must be what the items add
up to, and the four review subjects must each be acknowledged once. A captured catalogue
epoch may precede the edition's. A time series captured at the edition's epoch must share
its catalogue fingerprint.

An item carries its position, stable key, kind, exact artifact/version/materialization,
title, caption, layout, the definition/payload/presentation/input-vector digests, the
frozen payload, its captured warnings, the renderer profile and build it was captured
under, its frozen input manifest identity, its author with a `human`/`agent`
authorship, its resolved citations and, for a response table, the coverage counts
(cells, cells with a retained result, cells missing). The shared evidence names every
consumed run at its canonical revision, the catalogue epoch and fingerprint at publication,
every experiment context revision, the declared condition of every planned run, every response
specification version with its digest and method, and every retained source by
identity and SHA-256. A response table supplies the conditions of its planned rows and a
time series the sources it parsed. A KPI supplies the role and block each planned
contributor froze at capture, and the original uploads its contributors' scalar manifests
pinned. The manifest names the publisher, the publication instant, the
renderer profile `publication-v1`, the four acknowledgements and the distinct authors.
It carries no secret, storage path or audit transcript.

`manifest_hash` is the digest of the canonical manifest bytes under
`artifact-canonical-json-1`. A read returns the manifest exactly as stored; nothing is
redrawn from current science.

## The publish command (2026-09-06)

`POST /api/boards/{board_id}/publish` is a human scientist's command behind the
default-off `reports` capability. It requires `Idempotency-Key`, `If-Match` of the form
`"board:<board_id>:<revision>"`, one to twenty-four item pins with unique keys, each
naming the exact artifact, version and materialization the publisher reviewed, and
`acknowledgements` in which `narrative`, `sources_and_quality`, `warnings` and `pins`
are each literally `true`. A narrative item also lists the citations the publisher
reviewed as `(evidence_item_key, materialization_id)` pairs.

Order inside `execute_command`, after the scoped advisory lock, live authority, the
capability gate and receipt replay:

1. Refuse a publisher that is not a human's own session (`403 human_publisher_required`)
   even when its membership is scientist. Delegated credentials are
   denied by the same rule.
2. Take the board's advisory lock and read its next edition ordinal.
3. Share-lock the pinned artifacts in identity order and load each chain. A hidden or
   absent pin is a generic `404 not_found`. A materialization that does not belong to
   the pinned artifact and version is `409 publication_pin_mismatch`; an archived
   artifact `409 publication_artifact_archived`; a pinned version that is no longer the
   artifact's head `409 publication_definition_not_current` (an older definition is not
   current merely because its source run did not change); a payload that no longer
   validates or names an unknown renderer `409 publication_item_unsupported`.
4. Refuse a timeseries item with no retained point and a KPI with no eligible result
   (`409 publication_item_empty`). A response table may carry missing cells; the
   manifest reports them as coverage counts.
5. Resolve every narrative citation to the evidence item it names. The narrative's frozen
   citations and the acknowledged citations must be the same set, and the cited item
   must pin exactly the cited materialization; otherwise
   `409 publication_citation_unresolved`. A chart refreshed after the text was written
   is never silently rebound.
6. Enforce the budgets: at most 24 chart panels (one per distinct variable and unit),
   96,000 retained points and 16 MiB of frozen payload (`413 publication_too_large`
   naming the budget).
7. Compare the frozen dependency edges across items. A run, experiment or response
   specification consumed at two different revisions is `409 publication_items_incoherent`,
   naming the identity kinds. Catalogue scopes conflict when two items pin different digests
   for the same metric over the same consumed units. Digests over different unit trees are
   not compared; each item's own freshness judges them. Edges with an epoch alone compare
   epochs among themselves.
8. Read the current input vector under the shared fence's share locks — the pinned runs
   and experiments in canonical identity order, each pinned response with its newest spec
   version, every cited artifact, and finally the catalogue epoch. An item whose edges
   are not fresh is `409 publication_inputs_changed` with its reasons. Catalogue freshness
   follows the artifact's run scopes, legacy run epochs or response cells.
9. Build the manifest, insert the edition, its ordered pins and citation pins, stage the
   strict audit row (`report_publication`, `create`) and commit with the receipt.

Lock order is board (advisory), artifacts, then the shared input-vector fence's own
order ending with the catalogue epoch. Nothing is
prepared, refreshed or rendered during publication, and a refusal at any step publishes
nothing. Later refreshes, new versions, run edits, curation, archival, template edits
and renderer upgrades leave the stored edition and its hashes unchanged.

## The Reports reads (2026-09-06)

`GET /api/report-publications` and `GET /api/report-publications/{publication_id}` are
viewer reads, `private, no-store`, default 25 and at most 100 per page behind a stable
cursor scoped to workspace, optional `board_id`, and search. The `search` parameter matches
a literal, case-insensitive substring of the frozen edition title. A hidden, foreign or absent edition
is a generic `404 not_found`. The detail returns the stored manifest and an `ETag` of
`"report_publication:<id>:1"`; an edition has exactly one revision. Frozen response tables
accept `biological` and `technical` in their stored payloads. The renderer reads them as
`independent` and `grouped`, and restore validation checks hashes against the captured
spellings.

Every read reports a separate `source_status` from the pinned inputs and their current
catalogue scopes. `source_state` is `current`, `newer` (a pinned run, experiment, response cell
or catalogue input changed, with reasons) or `unavailable` (a pinned run or experiment was
archived or a response retired); `definition_state` is `newer` when any pinned version
is no longer its artifact's head; `evidence_state` is `newer` when any pinned
materialization is no longer its artifact's head evidence. The status describes what
has moved past the edition; it never changes what the edition shows.

## Routes (2026-09-06)

| Route | Role | Notes |
| --- | --- | --- |
| `POST /api/boards/{board_id}/publish` | scientist, human session only | `Idempotency-Key` and `If-Match` required; 201 with `Location` |
| `GET /api/report-publications` | viewer | `board_id`, `limit`, `cursor`, `search` |
| `GET /api/report-publications/{publication_id}` | viewer | Stored manifest plus separate source status |

The command is gated by the `reports` capability, which is default-off. The reads are available without it. `reports.read` and, for
a human scientist, `reports.publish` are projected in session capability discovery with
the `reports.*` limits.

## Live board integration (2026-09-07)

The board follow-up now uses `boards (id, workspace_id)` as a composite foreign-key
parent. The command resolves the board in the active workspace and share-locks its
current row before comparing the supplied `If-Match` with `record_revision`, using the
same precondition helper as board edits. Missing preconditions are 428; stale or
malformed ones are 412 with the current revision and ETag. Archived boards are
`409 board_archived`.

The edition takes its title, item order, captions, layout and citation pins from the
locked board. The request's exact item keys and artifact/version/materialization pins
must match all current board bindings; omitted or extra items are
`409 publication_pin_mismatch`. A `current` binding must match the artifact's locked
head materialization; a pinned binding must match its saved materialization. Request
citation acknowledgements must match the board's saved citations. The existing
freshness, definition, coherence and budget checks still apply. Publishers also take
the edition advisory lock after the board share lock to serialize edition allocation;
a share lock alone allows simultaneous publishers to choose the same ordinal.

The immutable detail read and publication receipt both expose the HTTP `ETag` header
with exactly `"report_publication:<publication UUID>:1"`, including quotes. Source-status
changes do not advance this immutable edition identity.

Board items use `PublicationLayout`. The default is `width: full` with
`page_break_before: false`. In both views, consecutive half-width items pair left to
right on wider screens and in print. A half-width item without a partner takes the full
row. A page break starts a new printed page and starts a new row in either view.

Publication copies each item's layout from the locked board into the manifest and the
item pin. Later board edits leave the edition's layout frozen. Revision
`board_item_layout_20261208` preserves existing editions' evidence and layouts and
recomputes their canonical manifest byte lengths and hashes for the current format.

Source digest reconciliation also remains unresolved: `SourcePin.source_sha256` is
required, while an artifact dependency can have a null source digest. Publication
continues to refuse that evidence with `409 publication_source_unverified`. The
smallest recommended reconciliation is to allow an explicit null digest in the shared
source pin and render it as unverified, retaining the source identity; it must be agreed
across the manifest and renderer before manual-origin evidence can be published.
