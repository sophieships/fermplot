# Response refresh and scientific history

Accepted direction: 2026-09-12. Implementation and local verification are complete.
[PR #802](https://github.com/sophieships/fermplot-redesign/pull/802) records hosted
checks and merge status; the scientific regression gate merged in PR #801.
This document is the current implementation
tracker and decision ledger; older manual behavior-version proposals in #781 and
the September 11 assessment are superseded by the accepted direction below.

## Accepted product behavior

- Opening an editable analysis requests a bounded refresh of its selected responses
  when their scientific dependencies have changed. The frontend issues an explicit
  authorized command; GET reads remain free of side effects. Requests are deduplicated
  across repeated openings and concurrent clients. Deployment does not fan out work
  across workspaces, and reading a page never starts an unbounded cohort traversal.
- A successful refresh advances the live result and preserves immutable earlier
  executions and evidence. Show a visible scientific-change notice and an inspectable
  comparison/history. Equal scalar values do not imply equal scientific evidence.
- Pending, failed, cancelled or expired refreshes keep the last successful result
  visible with its actual freshness and the refresh status. Reopening the same failed
  dependency set does not create an automatic retry loop. Explicit resubmission uses
  current authority and the existing command protocol.
- Completed experiment snapshots, published evidence and narrative pins remain fixed.
  This wave does not reopen completed studies or silently update historical citations.
- Initial scope is planning and responses. Saved artifacts, reports, screening and
  delegated access remain outside capability enablement in this wave.
- Preserve history under existing retained-storage quotas and capacity controls.
  Quota exhaustion refuses new work without deleting or replacing old evidence.
  Cold storage and automatic history deletion are deferred until measured need.
- Preserve the current initiating-credential expiry and live revocation, membership,
  role and capability checks. Browser session refresh does not extend an existing
  job's authority. Longer-lived or unattended job authority is not introduced.
- Retain build/dependency identities, exact original evidence and meaningful method
  and schema identifiers. Actual recomputation and scientific differences replace
  the proposed manual per-build behavior-classification/attestation gate.

## Architecture and implementation boundaries

Reuse response batches/jobs, retained executions/manifests, the conditional current
pointer, command receipts and contained workers. No second calculation engine,
parallel history store or general historical-version dispatcher is required.

The server owns the dependency identity: selected workspace/study/run/response,
effective specification, run data revision, relevant catalogue and active plan,
evaluator implementation and input-preparation implementation. A client-provided
fingerprint is never authority to admit or publish work. Resolve dependency metadata
within the existing coherent bounded read/admission protocol without scanning the
observation stream just to discover staleness.

Explicit manual recompute retains its existing semantics. Automatic refresh admits
only missing/stale pairs that do not already have matching work or a terminal attempt
requiring deliberate resubmission. Capacity applies to newly admitted work, with
all-or-nothing admission. Existing batch constraints require a deliberate append-only
change before sparse or zero-job refresh receipts can reuse that model.

Worker execution and publication must agree with admission dependencies. Preserve
token/lease/cancellation/deadline and final authority fences. A late older execution
must not overwrite a newer successful live result. A valid execution that cannot
advance the live pointer remains immutable history with its truthful job outcome.

History and comparison are bounded viewer reads over immutable retained evidence.
Resolve every nested identity in the selected workspace/study before returning data;
hidden, foreign and mixed objects remain generic 404s. Use typed records and existing
payload/SQL deadlines. A history page does not scan all retained observation chunks.

Compare value, unit and conversion context, outcome/reason, quality/exclusions and
accounting, specification, resolved windows/times and selected origins. Separate
execution identifiers and implementation metadata from scientific changes. Show when
inputs, settings or software dependencies changed without asserting that software
caused a numerical difference when other dependencies also changed. Restore the
currently omitted API window evidence as part of this provenance path. Include a
bounded digest and counts of retained input records so changed non-extremum inputs
are detectable even when the scalar is equal. A changed retained-input digest reports
changed evidence bytes; it does not by itself imply a numerical change or significance.

Existing version-1 evidence must remain readable and unchanged. The September 11
prototype inventory found 251 manifests and 242 current pointers; those counts are
historical observations, not a current inventory. Never fabricate old job admission
dependencies from today's data. Recheck durable state before any release; all schema
changes are new forward-only revisions preserving existing rows.

## Work packages and live status

| Package | Deliverable and acceptance | Status |
| --- | --- | --- |
| Foundation | PR #801 regression profile, candidate verification and failure proof | Merged after all 14 local lanes passed at `62e2b0f0` in 672.8 seconds and matching hosted checks passed |
| Policy and tracking | Dated contract amendments, accepted defaults and this gate ledger | Accepted direction recorded; GitHub and owner ledger reconciled |
| Backend identity | Append-only dependency pins, resolver freshness, old-record readability, publication race fences | Implemented; focused checks pass; independent review fixes integrated |
| Refresh command | Bounded sparse admission, concurrent deduplication, no-op receipts, terminal-failure suppression and explicit resubmission | Implemented; focused checks pass; independent review fixes integrated |
| History and differences | Scoped bounded immutable history, typed scientific differences, window evidence | Implemented; focused checks pass; independent review fixes integrated |
| Frontend | Existing results UI gains refresh status, change notice, accessible history/diff and scoped one-time trigger | Implemented; 2,307-test full frontend gate and desktop/mobile/keyboard synthetic browser checks pass |
| Verification | Focused race/authority/history tests, scientific regression, populated migration tests and browser checks | Independent review, populated upgrade, corpus candidate and all 14 combined CI lanes pass |
| Integration and shipping | Review findings resolved, full gate on final candidate, draft PR to ready and merge | Final local gate passed; merged foundation integrated with identical validated file contents; PR #802 records hosted checks and merge status; no production deployment |
| Release preparation | Candidate-specific synthetic upgrade/restore and resource evidence; list remaining real-pilot inputs | Populated previous-head upgrade preserved the retained graph exactly; operational activation remains separately gated |

Implementers use isolated worktrees and distinct short disposable database bases.
The backend owns the single migration sequence; frontend work follows the agreed API
contract. Parent review handles scope, integration and incremental corrections.
The owner accepted discretionary review cadence on 2026-09-12. Parent review handles
small increments; independent Astra High review is used when a completed change merits
fresh scrutiny, especially backend contracts/migrations, authorization/publication
fences and the integrated scientific workflow. The original reviewer verifies fixes
in the same context where possible. Record concrete findings and their disposition
alongside validation rather than creating a separate approval system.

## Verification and merge gates

- Refresh: unchanged dependencies produce no job; concurrent openings deduplicate;
  only newly needed pairs consume capacity; mixed-workspace and noneditable requests
  refuse; failure/expiry does not silently retry on another opening.
- Execution: evaluator/resolver/data/catalogue/spec/plan races cannot mislabel work or
  advance an incorrect pointer. Failed or unauthorized refresh preserves the old
  result. Existing cancellation, containment and signed-expiry checks still apply.
- History: old version-1 records survive migration; new immutable fields cannot be
  rewritten; historical/completed/published pins remain unchanged; scoped history and
  differences are bounded and discriminate scientific changes from metadata changes.
- UI: trigger isolation across workspace, credentials and selection; repeated renders
  do not enqueue work; old values remain readable during refresh/failure; visible
  before/after and unchanged-science cases; keyboard, desktop and narrow-screen checks.
- Scientific baseline: intentional API evidence changes receive an explicit reviewed
  baseline diff; independent goldens remain separate. The complete corpus profile and
  pipeline perturbation proof remain required.
- Use canonical Make targets: focused checks during work, `make ci-changed` during
  integration, and `make ci` before the final push. Run `make ci-scale` when a change
  touches the ingestion, corpus-loading, reset or measurement-lineage production paths,
  and before release. Run applicable populated migration and Linux runtime tests.
- Keep PRs draft while iterating. After local validation and reviewer findings are
  resolved, mark ready and merge with successful required checks. Waiting uses one
  check per scheduled wake, normally no more frequently than ten minutes; disable
  temporary follow-ups after completion.

## Review and verification evidence

- Independent Astra High review found missing consumed resolver dependencies and an
  unqualified relation in the new pointer-order trigger. The integration includes the
  missing eligibility/catalogue/unit-ratio sources and `public.response_jobs`; source
  mutation and temporary-table shadow regressions pass. The original reviewer verified
  those fixes and historical serialization; no actionable review findings remain.
- Parent integration review caught new default fields changing old frozen publication
  payload hashes. Backend serialization and frontend parsing now preserve absence of
  only those newly added fields in historical payloads. Existing frozen fixtures remain
  unchanged; focused canonical-byte/hash and frontend round-trip checks pass.
- The complete 19-case/83-response candidate and pipeline perturbation proof were
  verified. Baseline review accepted exactly 27 added window-evidence fields across
  `preview-0001` and `edge-contracts`; scientific values and prepared-input goldens did
  not change. Only those two public-read expectations were updated.
- Browser checks used the actual frontend components/styles with synthetic mocked API
  responses at desktop and 390-pixel mobile widths. They covered retained stale values,
  pending/failure/resubmission, success notices, same-value changed input evidence,
  metadata-only unchanged science, drawer scrolling and keyboard focus restoration.
  There were no browser errors or page overflow. This is UI evidence; real admission,
  worker execution, history and publication fences are covered by database tests.
- Parent frontend historical-payload fix passed 488 affected tests and lint/typecheck;
  backend historical-payload/unit-ratio fix passed 81 focused unit tests.
- A populated previous-head upgrade preserved jobs, attempts, specs, executions,
  results, manifests, pointers, sources and retained chunks/blobs exactly. Legacy
  dependency pins remain null; the next admission receives a larger sequence value.
- The first combined gate exposed eight historical migration tests blocked by the new
  revision's unconditional downgrade refusal and an empty-cell assertion missing the
  two explicit null live-read fields. The corrected edge case passes with its baseline
  unchanged. Safe-unused downgrade now passes all 11 focused/historical migration
  cases and the real-worker legacy downgrade/reupgrade rehearsal preserves exact rows.
  Any refresh batch or pinned job still blocks downgrade. A bounded subprocess test
  reproduces and resolves transitive CI failure handling while preserving independent
  lanes. The subsequent full gate passed; matching hosted checks remain required.
- Subsequent combined runs exposed test-environment sensitivity: an unchanged
  150-millisecond command retry passed in isolation after failing under load, and
  planning cases accumulated a shared HTTP rate-limit counter. Planning and response
  fixtures now reset that counter on entry and exit, preserving active production
  limits. The full gate runs with a four-CPU lane budget; its test inventory is unchanged.
- Final unconditional `make ci` passed all 14 lanes at `cfc96246` in 751.9 seconds:
  2,609 backend unit tests, 1,156 PostgreSQL integration tests, 2,307 frontend tests,
  41 Linux response containment cases and 13 Linux export containment cases, plus
  static checks, production build, documentation and dependency audit. Integration
  includes the complete scientific profile and perturbation proof. Merging the
  prerequisite's final `origin/main` changed no tracked file contents.

## Remaining decisions and what they gate

| Input or decision | What it gates | Work that can proceed now |
| --- | --- | --- |
| Named scientific reviewer, pilot question, permitted dataset/users, metric/unit/basis allowlist | Scientific acceptance and real-pilot catalogue activation | Implementation, synthetic oracles, UI and isolated rehearsal |
| Expected concurrent users and normal/largest workloads; monthly spending ceiling | Production capacity, quota/concurrency settings and infrastructure spending | Measure synthetic workloads and report resource costs |
| Release owner, acceptable interruption and timing constraints | Production migration window, service restart and capability enablement | Build/test mergeable code and prepare upgrade/restore procedures |
| Longer-lived job delegation | Only future long-running/unattended jobs beyond current signed expiry | Preserve current expiry and implement clear explicit resubmission |
| Cold-storage tier or deletion/retention cutoff | Only future archival automation or evidence deletion | Preserve history under current limits and measure growth |
| Additional capabilities beyond planning/responses | Their individual pilot scope and enablement | Complete the selected response workflow with other gates unchanged |

These release choices do not block the development wave. No real data permission,
scientific approval, spending increase or maintenance allowance is inferred from
synthetic tests. Retaining release images and preserving merged migrations are already
settled requirements and need no new owner decision.

The stale acceptance runner reference to `comparison-view.test.tsx` is a small
verification follow-up; correct it before using that acceptance command as evidence.
Open issue labels can lag merged code (notably earlier authentication fixes); reconcile
specific tracking against source before assigning duplicate work.
