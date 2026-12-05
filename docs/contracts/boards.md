# Editable boards and their narrative citation pins

Locked decisions for the board graph, the bindings a board item may hold and the way a
narrative stays attached to the evidence it was written against. Related contracts:
[immutable artifacts](artifacts.md), [typed scientific queries](scientific-queries.md),
[workspace ownership](workspace-ownership.md).

## The graph and what the database enforces (2026-09-06)

Revision `boards_20260906_01` adds three tables. `boards` is a workspace-owned editable
identity, `board_items` is its ordered placement of artifacts, and `board_citations` is
the set of pins one narrative item was written against. A board holds **arrangement, not
evidence**: no payload, hash or scientific value is stored here.

Parent chains are relational, not advisory.

- A board item's foreign key to `artifacts` carries the **kind**, so an item's recorded
  kind can never disagree with the artifact it shows.
- A pinned item names `(pinned_materialization_id, pinned_version_id, artifact_id,
  workspace_id)` on `artifact_materializations`, so a pin must belong to that artifact's
  own definition. A `current` item names no pin and follows the artifact head.
- A citation names `(board_id, evidence_item_key, cited_artifact_id)` on `board_items`,
  so it can only cite an item that is on this board and can only name that item's own
  artifact.
- A citation also names `(cited_materialization_id, cited_version_id, cited_artifact_id,
  workspace_id)` on `artifact_materializations`, so the frozen pin belongs to the same
  artifact and definition.
- A citation carries `narrative_kind` into its key to the citing item, fixed at
  `markdown:v1`, so only a narrative item can hold citations.
- There is **no board reference column** on a board item, so a board cannot contain
  another board, and no composite item exists.

Triggers enforce what a revision counter cannot. A board is archived, never deleted; its
identity, creator attribution and template provenance are frozen; every update must
advance `record_revision`, which is the `If-Match` ETag; and an archived board refuses
every further edit. A board item's identity, artifact, kind and template provenance are
frozen once placed, and its `origin` may only ever move from `template` to `detached`. A
citation row is inserted or removed, never edited: a rebind is a new pin, and the digest
it records is checked against the materialization it pins, so a citation cannot claim a
digest the frozen evidence does not have.

A board's `item_count` is the count of its own items, checked at commit: an item
cannot join or leave a board except in a command that restates the count, and therefore
advances the revision the `If-Match` ETag names.

Every reference into the artifact graph is `ON DELETE RESTRICT`, and a board item is an
ordinary deletable row. Removing an item therefore deletes one row on the board and
nothing else: the artifact, its versions, its materializations and its dependency edges
are untouched, and the runs, acquisitions, sources and executions those edges pin remain
undeletable.

## Bindings, citations and rebinding (2026-09-06)

An item is bound `current` or `pinned`. A `current` item shows its artifact's head
materialization and moves when the artifact is versioned or refreshed. A `pinned` item
shows exactly one materialization for good. There is no `follow_latest` definition
adoption: following current data means a staleness indicator plus an explicit refresh,
never automatic computation.

A narrative's citations are pinned twice over: the `markdown:v1` payload freezes the
exact materialization and payload hash each citation resolved to, and the board records
which same-board item key shows that evidence. Refreshing a chart therefore changes what
the chart item displays and leaves every citation exactly where its author put it. A read
reports each citation's `state` as `current` when the cited materialization is still the
one its item shows and `older` when it is not; `older` is the signal that a review and an
explicit rebind are needed before publication.

Rebinding is deliberately two explicit steps, because the narrative's own saved evidence
is immutable: publish a new narrative version citing the new materialization, then submit
a board revision whose citation pins name it. The set of pins a board records for a
narrative item must equal the set frozen into that item's own saved payload; a submission
that disagrees is refused `422 board_citation_mismatch` and nothing is written. A
narrative placed with no citations at all is refused the same way when its payload froze
some, so an unresolved key can never silently bind to another item. While one item shows
a cited artifact the materialization alone names the item; where two items show it, the
label the narrative froze for that citation is what says which of them the author meant,
and an `evidence_item_key` that disagrees with it is refused
`422 board_citation_label_mismatch`.

Uncited prose stays authored text. Attribution is server-derived on every board and item:
`principal_type` decides whether a read reports `human` or `agent` authorship, and a
credential verifier is never stored.

## Commands and reads (2026-09-06)

| Route | Role | Behaviour |
| --- | --- | --- |
| `GET /api/boards` | viewer | Newest first, default 25, max 100, stable cursor scoped to the workspace, state, and search. `search` matches a literal, case-insensitive title substring |
| `POST /api/boards` | technician | 201; creates the identity and its first items |
| `GET /api/boards/{id}` | viewer | Board, ordered items, evidence, freshness, citation state; `ETag` |
| `PUT /api/boards/{id}` | technician | Replaces title, mode and the complete ordered item list |
| `POST /api/boards/{id}/archive` | technician | Archives the identity, preserving every item |

Every response is private and unstored, and a hidden, foreign or absent identity is a
generic `404 {"code": "not_found"}` that never echoes the requested id. Commands run
through the shared receipt machinery behind the default-off `artifacts` capability.
Create and instantiate require `Idempotency-Key`; `PUT` and archive take it when sent, and
the runner mints it otherwise. `PUT` and archive require `If-Match`. A repeated key
returns the original receipt, so one instantiation or one create yields one board.
Missing preconditions are `428`, stale ones `412`, and a reused key with a different body
is `409 idempotency_key_mismatch`. Two edits under different idempotency keys take
different advisory locks, so a command locks the board row before it compares `If-Match`:
the loser waits for the winner's commit, reads the advanced revision and is refused `412`.

`PUT` submits the whole document. An item that keeps its key and its artifact keeps its
identity, placement time and template provenance; the rest is replaced. Positions are the
ordinal of the submitted list rather than a separate field, so a reorder cannot disagree
with itself. An item whose artifact has no evidence yet is refused
`422 board_item_evidence_missing`; a pin naming another artifact's materialization is a
generic `404`.

Board reads compute freshness for every item in three grouped reads over the artifact
dependency edges plus the same bounded current-identity lookups a single artifact costs.
Nothing on a board read touches an observation table.

## Code-owned starter templates (2026-09-06)

Three templates ship in code and nowhere else: `run-comparison:v1` (a chart plus a
narrative), `study-response-review:v2` (the prepared response table, one approved summary
statistic per block and a narrative) and `study-review-document:v1` (a chart, the response
table and a narrative). Each has a version and a hash over its own canonical declarative
definition: its typed slots and one spec per generated item, carrying slot placeholders.
**A template contains no concrete run, acquisition, metric, experiment or response identity.**
A version never changes: a changed definition ships under the next version's key and the
earlier version leaves the catalogue. A board keeps the key, version and hash it was made
from.

A KPI item may be declared `per_block`, as the `indicator` of `study-response-review:v2`
is. When the prepared summary of its selection reports a declared block, the item becomes
one `kpi:v1` per block that summary reports, the unblocked cohort included, each naming
its block. They take the item's place in the summary's block order, keyed `indicator-1`,
`indicator-2` and so on, each with `column_span` 12 divided by their count, at least 3,
which a grid-mode board shows side by side, and the narrative cites each of them. A selection with no declared block gets the one
declared KPI under the item's own key, full width. Learning the blocks reads the summary
once more, under the same snapshot and deadline, after every series projection and before
any item is prepared. The definition carries `per_block` only on an item that sets it, so
the field leaves the hash of every other template unchanged. A template whose blocks would
place more items than a board holds is refused with `422 template_item_limit_exceeded`,
naming the requested count and the allowance, before any item is prepared.

Slots are typed and closed: `run_ids`, `acquisition_ids`, `metric_id`, `experiment_id`,
`response_id`, a bounded `title` and bounded narrative `text`. A binding supplies exactly
the slots its template declares; a missing required slot is
`422 template_binding_incomplete`, a slot the template does not declare is
`template_slot_unknown`, and a selection outside a declared size is
`template_slot_too_small` / `template_slot_too_large`. Each generated item's title is the
bound title followed by the item's own suffix, such as `: mean, block A`, and an item
whose bound definition its kind refuses, a title past the artifact title limit included,
is `template_binding_invalid` naming that item. There are no partial bindings, no
personal or workspace template CRUD, no arbitrary extraction, no nested composition and
no automatic upgrades.

Preview and instantiate charge **one aggregate budget across every item**, not one
allowance per item: the retained points, discovered series and payload bytes of the whole
template are added together and compared against the same ceilings one interactive query
gets. Exceeding any of them refuses the whole operation with
`422 template_budget_exceeded` naming the limit, the item, the requested total and the
allowance. Every series item is first projected through the same discovery count the
interactive estimate uses, against what the items before it leave, so a template whose
whole set is unaffordable refuses before one observation is extracted for the items it
could have afforded. A prepared experiment item is not projected: its estimate would read the
cohort a second time and reports nothing these ceilings charge. The whole template also
shares one wall-clock deadline, the one an interactive read is given, checked before
every projection and every preparation; spending it is
`503 template_deadline_exceeded` with `Retry-After`. Both routes take exactly one shared
interactive preparation slot and give it back the moment preparation ends, before the
command transaction opens. Instantiate resolves the capability gate and its retained
receipt before it prepares anything, so a disabled capability and a repeated key each
cost nothing to refuse or replay.

`POST /api/templates/{key}/preview` is viewer-scoped and creates no domain, artifact,
version, materialization or board row. A narrative item returns no payload and no
definition hash, because its citations resolve to materializations that do not exist until
the template is instantiated; it reports the sibling item keys it will cite instead.

`POST /api/templates/{key}/instantiate` is technician-scoped and all-or-nothing. Every
evidence item is prepared under one scientific snapshot outside the command; the command
fences the whole prepared set under one pass of share locks and then inserts every
artifact, definition, materialization, board, item, citation, receipt and audit row, or
inserts none of them. The narrative is prepared last, inside that transaction, because its
citations name materializations the same transaction just created. A repeated
`Idempotency-Key` returns the original receipt, so one key yields one board.

The board persists the template key, version, hash and the exact bindings, and every
generated item persists the same identity plus the template item key it came from. Those
provenance columns are frozen by a trigger. An item may be explicitly detached, which
moves its `origin` from `template` to `detached` and keeps every provenance column; the
reverse transition is refused at the database boundary. Detaching a manual item is
`422 board_item_not_from_template`.

`GET /api/templates` and `GET /api/templates/{key}` return only code-owned definitions.
They carry no workspace row and are identical for every caller, so they are classified
`global` / `authenticated_global` rather than workspace-scoped, matching
`GET /api/artifact-kinds`.

## Archived artifacts on a board (2026-11-07)

A board write never newly places an archived artifact. `POST /api/boards` and `PUT
/api/boards/{id}` refuse an item whose artifact is archived with
`409 {"code": "artifact_archived", "item_key": ...}`, the code an archived artifact's own
commands already answer, and nothing is written. Resolution share-locks every artifact the
document names, so an archive that commits first is seen and refused, and one that
commits second waits for the board write.

Archiving an artifact that a board already places is not refused, and the item stays.
The artifacts contract already lets a narrative cite archived evidence and reports it as
`citation_removed`, and a citation can only name an item on the same board, so that item
has to survive the archive. A `PUT` that keeps such an item under its key and artifact is
accepted. Publication names it with `409 publication_artifact_archived` and its
`item_key` ([report publication](report-publication.md)); the author removes the item,
and rebinds any narrative that cites it, before publishing.

## An archived board's items and citations (2026-11-08)

"An archived board refuses every further edit" covers the board's children, not only its
own row. Revision `archived_board_kids_20261108_01` refuses every insert, update and
delete on `board_items` and `board_citations` while the parent board is `archived`, with
`23514 board <id> is archived`. Before it, an archived board's items still took caption,
layout and position updates and its citations took inserts and deletes; a joining or
leaving item was caught only at commit, by the item-count check.

Each child write reads the parent's state under `FOR SHARE`, which conflicts with the
archive's own update of the board row. A child write already in flight makes the archive
wait for it, and a child write that reaches the board after an uncommitted archive waits
and is then refused. Archiving touches no item or citation, so the archive command is
unaffected. The guard checks only future writes, so no stored row needed a preflight.
