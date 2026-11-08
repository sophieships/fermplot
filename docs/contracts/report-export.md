# Report export contract

Locked 2026-09-07.

## Frozen input and ownership

`app.schemas.report_publication.PublicationManifest` is the closed input. It carries
ordered definition/version/materialization pins and hashes, frozen artifact payloads,
narrative authors, captions and layout, cohort/context/condition/source evidence,
warnings and counts, review acknowledgements, publisher/time and `publication-v1`.
It accepts 1–24 items, at most 24 chart panels, 96,000 retained points and 16 MiB of
frozen payload. Payload hashes, ordering, shared revisions and counts are validated.
Rendering never fetches current artifact heads or recomputes scientific values.

`publication_manifests.load_publication_manifest` reads the immutable publication row in
its owning workspace and validates its stored manifest. The publication's ordered item
pins and the artifact graph enforce complete dependency ownership through composite
foreign keys. Archived or newer source evidence does not change the stored edition or
prevent its export. Unknown and foreign publication identities remain generic 404s.

## Requests and downloads

- `POST /api/report-publications/{publication_id}/exports`: human technician;
  `Idempotency-Key`, explicit `html` or `pdf`, profile `publication-v1`. Returns a
  reference-only 202 command receipt. Replays identify the same request; changed input
  with the same key returns 409. The publication is immutable, so enqueue has no mutable
  version to advance. No compatible heartbeat within 30 seconds returns 503
  `export_unavailable` and `Retry-After: 30`.
- `GET /api/report-exports/{export_id}`: viewer; durable state and stored-file metadata.
- `GET /api/report-exports/{export_id}/content`: viewer; independently authorized;
  409 `export_not_ready` until successful bytes exist. Every download serves stored
  bytes with an attachment filename and SHA-256 identity. Re-download is byte-identical.

All routes use `X-Workspace-ID`, generic hidden-object 404, and private/no-store.
Service and delegated identities cannot enqueue. Delegated export access is not granted
by this contract. Filenames contain only a bounded ASCII title stem, publication prefix
and closed format extension. Formula-leading exported text is escaped.

## Durable control and final storage

`0034_report_exports.py`, revision `report_exports_20260906_01`, revises
`sample_hours_20260908_01`. It adds requests, attempts, files and worker heartbeats.
Requests freeze publication/hash/profile/format, receipt and safe initiating credential
identity. No bearer credential is stored. Attempts claim with a fresh UUID token,
30-second lease and 5-second heartbeat. The absolute render deadline is 120 seconds.
Expired tokens cannot renew or attach; finalizing an older attempt cannot change the
newer owner's request. At most three transient attempts are allowed. Lease loss,
supervisor loss, orderly worker stop and bounded database contention are transient;
validation, unsupported output, size, authority and render failures are permanent.

The coordinator reauthorizes before input loading and attachment. Rendering holds no
database transaction. Final attachment checks the token, lease and deadline, then
inserts at most 64 MiB of immutable BYTEA and commits success plus audit atomically.
It stores byte length, media type, SHA-256, manifest identity, ordered payload-hash
identity and renderer/browser/font/Node/image/profile metadata. A failed or stale
attempt publishes no file. Output rows reject update, delete and truncate. Cross-owner
request/attempt/file relationships use composite foreign keys. Publication request
ownership is constrained by the publication revision’s same-workspace foreign key.

## Rendering and containment

The dedicated `docker/export` image bundles the shared pure artifact renderer, Node,
ECharts, Chromium and DejaVu fonts. Browser/font packages come from a dated Debian
snapshot. Only the coordinator has database access. Each render process starts in a
new user and empty network namespace, receives only a frozen manifest and private work
paths, renders once and exits. Chromium sandboxing stays enabled. Startup probes must
prove the browser sandbox and network isolation before a worker heartbeat is registered.

`publication-v1` pins A4 portrait, 18 mm margins, light theme, en-US, UTC, device scale 1,
1024×320 SVG charts and disabled animation. HTML contains inline CSS/SVG, semantic
retained-point/scalar tables, sanitized narrative and lineage. Table headers repeat;
long labels wrap and chart figures stay with their captions. PDF prints this HTML,
never an authenticated app route. New PDF renders need not be byte-identical.

The worker container caps memory and swap at 1 GiB and provides a 256 MiB private temp
mount. Render processes inherit data and file-size ceilings. The supervisor records
pid/start identity before GO, monitors through pidfd, terminates the session tree on
exit/refusal and removes its attempt directory. Bytes are refused if tree exit cannot
be proven. Container shutdown ends descendants when its coordinator dies. A lost
attempt's unproven exit remains explicit in the control row.

Compose declares an opt-in `exports` service profile. Capacity must be measured on the
target host before deployment; the profile activates no capability by itself.
`make ci-export-containment` builds a UUID-tagged image, runs one Linux pytest worker
against the explicit disposable test database and removes its own container/image and
that target's test siblings. It never manages the compose database container.


## Publication precondition — 2026-09-08

The enqueue precondition is enforced against the immutable publication
ETag `"report_publication:<publication_id>:1"`, as exposed by the publication detail
read. Missing `If-Match` returns 428 `precondition_required`; malformed, weak, wildcard,
foreign or stale values return 412 `precondition_failed` with current revision `"1"`
and the exact ETag. Live authority, visibility and capability checks precede the
precondition check. Receipt identity includes the precondition: an exact replay returns
the same request; changing the header under a committed key returns 409
`idempotency_key_mismatch`. Refusals create no request, receipt or export audit.


## Coordinator-loss cleanup — 2026-09-07

An independent guardian owns each attempt directory and watches a coordinator pidfd
opened before guardian launch. It registers the render session before GO. Coordinator
death triggers pidfd-verified termination of every remaining session member and removal
of the private directory without waiting for container shutdown. The direct child's
parent-death signal and parent identity check cover the interval before registration,
when GO has not yet permitted descendants to start. Normal completion closes the
guardian's control pipe only after rendering and attachment have ended, triggering the
same directory cleanup. The guardian has no database credentials; lease recovery still
records the lost attempt with unproven database exit status.

## Open exports of an edition — 2026-11-07

`GET /api/report-publications/{publication_id}/exports`: viewer; the edition's export
requests newest first by `(created_at, id)` in the cursor form of
`docs/contracts/conventions.md`, each in the shape of `GET /api/report-exports/{export_id}`.
A repeatable `state` filter narrows the page; the export panel asks for `queued` and
`running`, so a reload resumes the open request instead of offering a second one. The
edition is authorized as for every other route here: hidden or unknown is a generic 404.

## Clock of leases, deadlines and heartbeats — 2026-11-08

Every export instant is read from the database clock, the clock every fence and the
enqueue freshness check compare against. A claim reads `clock_timestamp()` once after
the request lock and derives `claimed_at`, the 120-second wall deadline, the 30-second
lease and the first heartbeat from it. A lease renewal reads the clock after the attempt
lock and fences on that same instant. Worker registration and the worker heartbeat stamp
the database clock, so a worker on a lagging host stays fresh for enqueue. Lease
recovery, attachment and finalization stamp `finished_at`, `exit_confirmed_at` and
`released_at` from the database clock after their locks. The supervisor measures the
remaining wall time as `wall_deadline_at` minus the database clock once, after the
manifest load, and keeps it as a monotonic deadline for the guardian, the render child's
monitor and the framed reader; the host's wall clock never times an export.

## A failed request's finish after its own lock (2026-11-08)

Decided for #1916. This amends "Clock of leases, deadlines and heartbeats". Lease
recovery reads the database clock again after each request lock and stamps a failed
request's `finished_at` from that reading, so it never predates the request's own lock.

## Finalization's failed finish after the request lock (2026-11-08)

Decided under ADR-0010. This extends "A failed request's finish after its own lock" to
finalization. A finalizer that fails its request reads the database clock again after the
request lock and stamps the request's `finished_at` from that reading; the attempt keeps
the instant read after the attempt lock.

## An unreadable renderer line fails the attempt (2026-11-08)

Decided for #1942. A renderer line that starts with `{` but is not JSON, or is JSON without
a string `outcome`, is a render failure: the supervisor logs the refused line, up to 512
bytes, with the reason, stops reading, ends the render tree and finalizes the attempt with
the permanent code `render_failed`. The worker goes on to its next claim.
