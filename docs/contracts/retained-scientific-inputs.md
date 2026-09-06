# Retained scientific input storage

Decision date: 2026-09-05. This contract extends the scientific workbench and workspace
ownership contracts. Retained input execution reuses immutable `AnalysisRun` and
`AnalysisResult` history. Scientific writes use the existing responses capability,
which remains disabled by default, and require measured capacity before admission.
There is no implicit workspace allowance or retention expiry for published evidence.

## Shared volume admission

`retained_storage_capacity` identifies the measured upload volume by device number,
retains the operator's measurement digest, and reserves a minimum free-space floor.
`scientific_storage_budgets` separately limits each workspace's new immutable input
bytes. No rows are seeded. Existing sources, database/WAL, backup/restore and operating
headroom must be included in the operator's capacity measurement.

An upload reserves its maximum bytes before opening a writer. An upload request UUID
is a single admission, never permission for multiple writers to share a reservation.
Available physical space, less the measured floor and outstanding unwritten reserves,
must cover the new reservation. All writers on the retained volume must participate
before responses can be activated. Legacy upload admission is permitted only when no
capacity is configured and responses are disabled. Once configured, volume protection
continues even when responses are disabled.

The accounting transaction takes the volume control before the workspace allowance
and reservation. Admission authority precedes accounting. Domain locks follow it;
job, catalogue and audit locks follow domain locks. Helpers that open an accounting
transaction require a fresh connection or an Engine, never a caller's live transaction.

Committed upload bytes are reflected in physical free space. Release their unwritten
reserve only after durable file and database publication. A failed final bookkeeping
step must never cause deletion of that committed source. Unknown cleanup retains its
charge. A caller may release failed upload reserve only after closing its own writer
and confirming all its paths are absent and unreferenced. Immediate cleanup of that
caller's failed upload is separate from scientific orphan garbage collection.

## File exclusion and immutable evidence

Every source overwrite or deletion and scientific source publication shares a bounded
file lock. The first directory under the upload root is the source lock identity, so
parent or marker cleanup cannot evade the file's exclusion. Whole-volume reset takes
an exclusive volume lock; individual source operations take a shared volume lock
before their source locks, in sorted order. Lock files live beside the upload root so
a root reset cannot unlink its own exclusion. Symlink and traversal paths are rejected.
The private filesystem itself is trusted; this is inter-process coordination between
application writers, not a defense against an administrator replacing lock files.

Published source references pin the original source checksum, uploaded-file path and
retained bytes. Product deletion cannot discard those pins. Development database
rebuild must inspect pins before dropping the database, while holding the whole-volume
exclusion. Disposable isolated test databases and runner-owned temporary directories
remain test artifacts rather than retained product evidence.

Scientific chunks are at most 4 MiB and one execution is at most 2 GiB, 25 million
selected observations, 512 chunks and 1,024 retained source files. These are conservative
resource ceilings, not measured host-support claims. Chunks finalize durably before
database references and never overwrite a conflicting digest target. Failed database
publication leaves a charged orphan, never a dangling reference. No destructive
scientific garbage collection is enabled; later collection requires reference checks,
publication/attempt/backup exclusion and the contracted seven-day grace.

## Replay and release evidence

A closed manifest freezes the effective spec, implementation digest, consumed catalogue
and conversion proof, run/acquisition/origin identities, resolved window, ordered input
chunks, source checksums and exclusion accounting. Replay verifies retained file bytes
and executes the pinned method without consulting current observations, conversions or
window coordinates. A different implementation digest refuses replay.

Deployment activation requires an explicit capacity measurement, participation by all
retained-volume writers, and a file-inclusive backup/restore proof. A database-only
backup or a synthetic local allowance is not production restoration evidence.

## File and database lock order amendment (2026-09-05)

When an operation needs both file and database exclusion, the file exclusion is
outermost: file, live authority, volume capacity/workspace budget/reservation, domain,
job, catalogue, audit. Cleanup and publication must never acquire these in opposite
orders. Upload finish and abandonment acquire their own file exclusion and must be
called after a caller's source-write exclusion has ended. Finish requires the explicit
storage root and validates the full path ancestry before durability/accounting work.
