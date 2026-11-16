# Source Profile Contract

**Related contracts:** `docs/contracts/layout-profiles.md`,
`docs/contracts/source-interpretation.md`, `docs/contracts/workspace-writer-inventory.md`

A source profile is a workspace's reviewed reading of one lab file layout, approved once
and reused for every file of that layout. It is private product data: a profile, its
revisions and the staged example files they were proposed on belong to one workspace
(`workspace-ownership.md`). `app/services/source_profiles.py` holds the reads and the
command handlers; `app/api/endpoints/source_profiles.py` holds the routes.

## Two parts

A profile has two parts on two schedules. The **layout** part decodes the bytes: it is a
grammar 1 layout profile (`layout-profiles.md`), frozen into the interpretation of every
source read under it, so changing it changes what the bytes mean. The **channel rules**
part (metric, unit, ignore) becomes ordinary metric mapping rows that a reprocess can
change. A revision's body holds the layout part only: canonical JSON
`{"layout": <canonical layout profile>}`, with a database-generated SHA-256
(`body_digest`). The rules part arrives with #2042.

## Profiles and revisions

`source_profiles` holds the profile: its name, unique within the workspace for good, a
`record_revision` that every committed change advances by one, and `retired_at`.
`source_profile_revisions` holds its numbered revisions, from 1, unique per profile. A
revision belongs to its profile's workspace through a composite foreign key.

A revision records the example it was proposed on: the staged file's SHA-256, the IANA
zone it was previewed in, and the preview digest the server computed under its layout
(`preview_digest`, null when the preview could not read the file at all). A revision is
`proposed`, then `approved` or `rejected` once, with who decided and when. An approval
also records the digest of the preview the approver saw (`approved_preview_digest`); the
proposal's digest stays.

The database refuses a revision inserted in any state but `proposed`, a revision inserted
or decided on a retired profile, any change to a revision but that one decision, any
delete of a revision or a profile, any profile update that changes its identity, name or attribution
or does not advance `record_revision` by one, and any update of a retired profile
(`source_profile_revision_immutable`, `source_profile_frozen`). Attribution columns hold
the audit actor name.

## Proposing

A proposal, at creation or later, names a staged file in the workspace
(`source_file_id`), the layout and an optional `timezone`. The server previews the file
under the layout before the command (`preview_staged_file`) and records the file's
SHA-256, the zone and the digest; the client sends no digest. A layout the preview
refuses is still a valid proposal and cannot be approved. A file over a preview bound is
`413 preview_bound_exceeded`; a layout that is not grammar 1 is `422
layout_profile_invalid`.

A later revision names the profile's current record revision in `If-Match`
(`"source_profile:<id>:<record_revision>"`, the `ETag` of a profile read and of every
profile command): absent is `428`, stale is `412`. A retired profile takes no revision.

## Approving

Approval takes the `preview_digest` the approver saw and a staged file holding the
example's bytes (`source_file_id`). The file may be staged again after the first copy
expires; a file whose SHA-256 is not the example's is `409
source_profile_example_mismatch`. The server previews it again under the revision's
layout and recorded zone, and refuses `409 preview_digest_mismatch` when the digest
differs from the one sent, and `409 source_profile_preview_refused`, with the preview's
refusal, when the preview carries one. Anything the digest covers can stale an approval,
a bound metric's catalogue entry among them.

Only a person on their own session approves: a principal that is not a user on a session
credential is `403 session_credential_required`, whatever its role, checked before the
preview and again inside the command. The one null credential is the development persona
of `AUTH_MODE=disabled`. The proposer may approve their own revision.

Rejection takes no digest. A decided revision refuses a second decision with `409
source_profile_revision_decided` and its state. A retired profile takes no decision.

## Retiring

Retirement is one-way: a retired profile takes no revision, no decision and no upload,
and keeps its name and its history.

## Uploads

`POST /api/upload` takes `source_profile_revision_id` in place of `layout_profile`;
naming both is `422 upload_layout_conflict`. The revision must be approved, in the
caller's workspace, on a live profile: otherwise `409
source_profile_revision_not_approved` with its state, `409 source_profile_retired`, or a
generic `404` for a revision in another workspace. The server reads the layout from the
revision, freezes it into the source's interpretation exactly as an inline layout would,
and records the revision on the data source (`data_sources.source_profile_revision_id`,
a same-workspace composite foreign key frozen with the other interpretation columns).
The upload's command checks the revision again under a share lock on its profile, so a
retirement that commits first refuses the upload. A duplicate of a source already in the
target run under the same interpretation answers with that source, whichever revision or
inline layout it was read under. Matching a file to a profile is #2041's.

## Routes and permissions

Every write needs workspace `technician` and an `Idempotency-Key`, and runs through
`run_scoped_command`; every read needs `viewer`. No route is open to a delegated
credential (`DENIED_OPERATIONS`). A profile or revision in another workspace is a generic
`404` on every route. The list is paginated newest first per `conventions.md`; a profile
read names its latest approved revision.

| Route | Operation |
| --- | --- |
| `POST /api/source-profiles` | `source_profiles.create` |
| `POST /api/source-profiles/{profile_id}/revisions` | `source_profiles.propose_revision` |
| `POST .../revisions/{revision_id}/approve` | `source_profiles.approve_revision` |
| `POST .../revisions/{revision_id}/reject` | `source_profiles.reject_revision` |
| `POST /api/source-profiles/{profile_id}/retire` | `source_profiles.retire` |
| `GET /api/source-profiles`, `GET .../{profile_id}`, `GET .../revisions/{revision_id}` | reads |
