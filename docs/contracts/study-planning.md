# Experiment planning command foundations

Decision: 2026-09-05. This contract covers planned experiment creation, metadata
and design authoring, execution binding, detail/list reads and authored activity.
Lifecycle transitions, reference runs and responses have their own commands;
responses are specified in `scientific-response-jobs.md`.

New authoring requires a scientist in the selected workspace. Create accepts an
explicit known experiment type and starts planned, with both revisions at one.
Existing experiments retain their IDs, metadata, objectives, home runs and original
timestamps. Known lifecycle values survive; every other stored status, including a
literal `legacy`, becomes compatibility state `legacy` with its original value in
`legacy_status`. Existing revisions start at zero and type is unknown. Legacy
classification, reopening and restoration are lifecycle transitions
(`POST /experiments/{id}/transitions`); metadata PATCH refuses those states.

The first design edit, response edit, execution binding or move, start, or analysis plan
edit pins the current conventions. A duplicate pins current conventions for the new
experiment and copies the source's analysis declarations. An experiment created without
design stays unpinned until first use. See the [analysis plan contract](analysis-plan.md).

Metadata edits change record_revision once when a supplied value actually changes.
They never change context_revision or Run.data_revision. A no-op retains a receipt
without adding authored history or audit. Revisions are decimal strings on the wire;
detail ETags are `"experiment:<uuid>:<record_revision>"`. Edit requires exact If-Match:
missing 428, stale/malformed 412 with current revision and ETag.

A command that creates an object requires an 8–128 character Idempotency-Key matching
`[A-Za-z0-9._~:-]+`; a binding or a move is one, because an item that names `unit` in
place of `unit_id` creates a planned unit. An edit, a transition, a condition edit, an
unassignment or a reference change creates nothing; without the header the runner mints its key
(`conventions.md`, "Idempotency keys"), and a sent key must match the same pattern. A
successful command retains a reference-only receipt identified by workspace, principal,
operation and key. SHA-256 of canonical validated body,
path and If-Match distinguishes identical replay from key mismatch (409). Original
success and replay return the same receipt body and original status; current state
is fetched separately. Replay checks current workspace, authority and reference
visibility before returning the retained receipt, and precedes precondition checks.

The transaction acquires the scoped key mutex, Workspace FOR SHARE, human User or
ServicePrincipal FOR SHARE, UserSession FOR SHARE when applicable, and Membership
FOR SHARE, in that order. It checks active workspace/identity/membership, live role,
signed access expiry and the matching unrevoked session family, or the current API
key hash. A credential-free identity is accepted only in registered development
with disabled authentication. Dependency-time authorization is rechecked during
publication. Target and non-null body references are also scoped before the route
role gate, so hidden references return generic 404 even to a visible viewer.

Changed domain state, immutable authored evidence, required audit and receipt
commit together. Audit strictness is a per-call requirement and never changes the
process environment. A failed audit or publication rolls the entire transaction
back. A 409 command_busy with Retry-After 1 represents bounded contention, and the
same key remains safe to retry. The default command budget is 15 seconds, with a
5-second lock-wait cap. Remaining time is recalculated before each statement and
commit, so repeated statements do not each receive a fresh full allowance. The
clock is checked at SQL/commit boundaries; pool checkout, network failures and
rollback cleanup are outside PostgreSQL timeout guarantees.

Owner assignment requires an active human membership and active user in the same
workspace. Unknown/foreign references return generic 404; a visible inactive or
service membership returns 422 owner_membership_unavailable. Inactive selected
owners remain resolved in detail. Predecessor self-reference returns 422 and a
cycle returns 409; actual predecessor changes serialize on a workspace relationship
mutex before experiment locking.

History, receipt, factor-version, condition and binding evidence is retained while
its experiment exists. Composite foreign keys enforce same workspace and experiment
lineage; unit/run checks protect the two sides of current binding versus run home.
Factor versions pin immutable content and must match their stable parent's kind.
Condition NUMERIC storage has explicit finite, 38-digit/18-fractional limits, avoiding
typemod rounding and permitting 21–38 digit integers. Condition reads return the stored
numeric values as plain decimal strings.
Planned factor values belong to the unit. Recorded values belong to the unit's execution
binding, including their correction and clear history. A recorded edit requires an open
binding and refuses an unbound unit with `recorded_condition_requires_binding`. Live design,
Compare, Results and exports project recorded values from the open binding. New exports and
completion snapshots carry `binding_id` with the recorded value. Existing frozen evidence
keeps its original payload. Legacy assignments whose authored revision falls within one
provable binding are attached to it, including bindings that predate authored history.
A legacy correction entered during a replacement run's binding belongs to that run and
retains its supersession of the earlier run's row. Assignments without binding evidence
are retained with their experiment in `condition_assignments_quarantine` and omitted from
live reads.
Existing home runs receive one unclassified unit in created-at/UUID order, including
archived runs. Backfilled binding time and authored change are null; migration does
not invent role, condition, replication, ownership or scientific time.

The implemented routes include GET/POST /api/experiments, GET/PATCH
/api/experiments/{experiment_id}, GET /api/experiments/{experiment_id}/activity, the
scoped discovery and design GET/PUT routes, and the execution membership POST routes
described below.
Reads preserve the existing list envelope and detail fields, add bounded counts and
resolved references, and send private, no-store. The activity page is bounded to
200 changes; each stored snapshot contains only changed bounded metadata fields. Each
change names the delegated credential its command acted through, or null, read from its
receipt (delegated-credentials.md, "Receipts name the credential").

The guarded workspace reset deletes experiments before their runs, permitting
experiment-owned history cleanup while retaining audit and identity. Parent deletion
uses deferred history references; ordinary child deletion cannot discard evidence
while the experiment exists.

## Scoped discovery delivery (2026-09-05)

GET /api/experiments/owners supplies paginated active human workspace memberships
with membership ID, display name and email; selected inactive owners remain resolved
by experiment detail. GET /api/experiments/facets supplies paginated distinct non-null
program strings. Both use viewer authority, explicit workspace filters, literal
substring search, default50/max200 pages and private/no-store. Optional programs
remain free entry; discovery creates no catalog or membership. Whitespace-only search
is 422 search_invalid; raw query length is bounded before trimming (255 owners,
120 facets). Owner selection does not require the platform-admin users API.

## Execution binding delivery (2026-09-05)

Scientist commands POST /api/experiments/{experiment_id}/runs and
POST /api/experiments/{experiment_id}/runs/{run_id}/unassign use the shared retained
receipt and exact experiment If-Match protocol. Binding explicitly selects an existing
empty unit or supplies a new unit with a confirmed role. Omitted inline unit position
appends after the highest retained position. A different existing run home conflicts;
only a reasoned move command may transfer that home. Active planned units and
non-archived home runs are each capped at 500, with no growth for oversized legacy
cohorts. A successful changed binding activates a planned experiment and advances
record/context revisions once. Same-binding no-ops advance neither counter.

A running unhomed execution may be bound; a new archived binding is rejected. Existing
archived binding no-ops remain valid in editable experiments. Unassignment requires a
nonblank reason of at most 2,000 characters before trimming and a non-running,
non-archived run. It closes the old interval, clears home/current pointer, and retains
the planned unit, roles, conditions, placement and all scientific execution data.
Run.data_revision never changes. Rebinding creates a new interval without rewriting
previous evidence. Existing unclassified roles are not inferred.

When a run gets a new binding, the command copies its unsuperseded recorded values from
its latest closed binding in the same experiment. The new rows keep the original author,
provenance and factor version. The binding change links each new assignment to its source
row. This applies to reassignments, moves and swaps. A cleared value stays missing, and
the earlier assignments stay with their original binding.

At transaction commit every current unit pointer and open binding interval must name
the same unit/run/experiment/workspace, and the Run home must agree. Existing data is
validated before enforcement; migration never invents binding timestamps or evidence.
Commands flush Run home before binding a unit and clear unit pointers before unhoming
a Run, preserving the original immediate home guards and their demonstrated lock order.

## Owner directory without addresses (2026-10-08)

GET /api/experiments/owners returns membership ID and display name only, and its search
matches display names only. Viewer authority covers every approved alpha user and the
anonymous demo session on the shared example workspace, so the directory never carries
or matches another member's email address.

## Owner directory limited to scientists and admins (2026-10-13)

GET /api/experiments/owners lists only active human memberships whose workspace role is
scientist or admin. Viewers and technicians are left out, so a viewer of the shared
example workspace, including the anonymous demo session, cannot read the names of the
approved alpha users who joined it as viewers. Assignment of an owner is unchanged.

## Lifecycle moves through one table (2026-11-07)

Binding or moving a run into a planned experiment starts it through the lifecycle transition
table, setting the fields `start` sets (`status`, and `started_at` when it is unset). The
start is part of the binding's one change, audit row and receipt, so revisions still
advance once.

Completion refuses an experiment with no non-archived home run (409
`completion_requires_home_execution`). The frontend offers `complete` on any active experiment
and shows that refusal.

Classifying a legacy experiment as `archived` names `archived_from_status` (planned, active or
completed), and restore returns it there. The classification still invents no milestone
time: `archived_at`, `started_at` and `completed_at` stay unset and no completion snapshot
is taken.

Planned and active are the only editable states. The experiment read carries this as
`editable`, and every writer that refuses an edit to a closed experiment uses one predicate.

## A session command is decided at admission (2026-11-07)

A command made with a session credential checks the session family's liveness once, at
admission, on the database clock, and share-locks the family until commit. A sign-out
from another connection waits for the commit. The signed access expiry is checked when the
request is authenticated and not again at commit; a delegated credential's expiry still
is.

## Declared experiment status moves (2026-11-07)

Decided for issue #1813 under ADR-0010. `EXPERIMENT_ACTIONS` in `core/experiment_status.py`
lists, for each lifecycle action, the status moves it makes and the lowest role that makes
it. `EXPERIMENT_STATUS` is their union. The transition table, the admin-only actions and
the start that binding and move-in make are read from it. A guard trigger on `experiments`
refuses any other pair when the status changes, and an ORM write of one fails before
flush. Existing rows are not judged, and creating an experiment is an insert, not a move.

| Action | From | To | Role |
| --- | --- | --- | --- |
| `start` (and binding, move-in) | `planned` | `active` | scientist |
| `complete` | `active` | `completed` | scientist |
| `reopen` | `completed` | `active` | scientist |
| `archive` | `planned`, `active`, `completed` | `archived` | admin |
| `restore` | `archived` | `planned`, `active`, `completed` | admin |
| `classify_legacy` | `legacy` | `planned`, `active`, `completed`, `archived` | admin |

Nothing moves an experiment into `legacy`.

## Milestone times record the last occurrence (2026-11-07)

Decided for issue #1839. `completed_at` is the time of the most recent completion and
`archived_at` the time of the most recent archive. Reopen keeps `completed_at` and restore
keeps `archived_at`, so an active experiment may carry both; status, not these times, says
whether an experiment is completed or archived. Each new completion or archive overwrites its
time. `archived_from_status` is not a milestone: restore clears it.

The frontend's lifecycle table is pinned to `EXPERIMENT_ACTIONS`. A backend test writes
each action's source states to `docs/contracts/fixtures/golden/experiment-actions.json`
(`make golden-openapi` regenerates it), and a frontend test checks that the frontend offers
each action from exactly those states for every status in the golden OpenAPI snapshot.

## Lifecycle times are the database clock (2026-11-07)

Decided for issue #1874 under ADR-0010. Each lifecycle move, including the start
that binding and move-in make, is one `transition()` on `EXPERIMENT_STATUS`. So
`started_at`, `completed_at` and `archived_at` are the database clock of the move's
transaction, the clock its change and audit rows use, not the API process's clock. Each
move's declaration names every column it writes; classifying a legacy experiment as `archived`
declares `archived_from_status` as a column its caller chooses. The change and audit rows
record the same fields as before.


## Effects captures

Completion manifest v3 adds one Effects outcome per response in the prepared matrix.
It names the capture when the live Effects read produced a fit. Otherwise it records
the read's refusal or withholding code. The fit uses the live read's home cohort.
Completion prepares Effects with the completed study's refresh rules. It loads a
scientific read snapshot, takes a preparation slot when there are responses to
capture, and fits after the snapshot closes. Under the publication locks it reloads
the Effects inputs and checks their digest. A changed selection or digest returns
`409 inputs_changed` with `Retry-After: 1` and leaves the study and receipt unchanged.
The caller can retry the same key. A committed key replays its receipt before preparation.
The completion detail returns the captured payloads alongside the manifest and scalar
pins. Version 1 and 2 manifests still read. The Effects screen for a completed study
shows the latest completion's fits and identifies the milestone by its time.

A capture retains the exact response payload, its inputs digest, the model version,
the analysis plan revision, and the cause and time of capture. An identical payload
for the same response reuses the original capture and its provenance. Composite
foreign keys bind the capture, its response and its citations to the same experiment
and workspace. The database retains captured evidence with the experiment and refuses
updates. Completion pins commit in the same transaction as the milestone.

`GET /api/experiments/{experiment_id}/effects/captures/{capture_id}` serves the
stored response and its provenance. Captures outside the visible experiment return
a generic 404. The live Effects endpoint keeps fitting from current data. The Effects tab saves
live outcomes as [artifact evidence](artifacts.md#the-five-kinds).
