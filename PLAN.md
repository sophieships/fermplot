# FermPlot v0.1 Core Data Trust Plan

Last revised: 2026-05-13 after the v0.1 mid-point code review.
Previously verified: 2026-05-10 against `main` at commit `03ba374`.

This plan is the durable source for the `v0.1-core-data-trust` GitHub issue queue
and long-running `/goal` dispatcher sessions. Keep `/goal` short; put scope,
dependencies, acceptance criteria, and verification evidence in GitHub issues.

> **Authoritative queue lives in issue #286.** The "Issue order" table below is
> historical context, not the working queue. After the mid-point review the
> execution order changed: refactor issues #312/#313/#314/#316/#317 now precede
> #294-#300, and #315 was folded into #298. Read the "Execution Order" section
> of issue #286 as the working queue. Each remaining issue body (#294-#300) was
> rewritten on 2026-05-13 to be its own single source of truth; do not read
> earlier comments on those issues — they are superseded.

## Verification Summary

I verified the attached planning draft against the repository rather than treating
it as authoritative.

Confirmed source of truth:

- `README.md` describes the current product surface: upload/ingestion, run views,
  metric library, normalized reads, file-level analysis, audit/auth foundations,
  and some placeholder areas.
- `docs/api-inventory.md` lists implemented API route families. Current routes
  include upload, file data, normalized data, runs, run comparison, run events,
  ingestion jobs/reprocess, metrics, audit, auth, settings, units, and docs.
- `docs/contracts/measurement-rw.md` is locked and says public run detail,
  comparison, bulk data, export, and analysis input should read curated
  `Measurement`; normalized rows are for quality review and rules debugging.
- `docs/contracts/metric-identity.md` is locked and says canonical metric identity
  is mutable `MeasurementType` plus `MetricRevision`, with stable public code and
  qualifier-aware semantics.
- `docs/contracts/run-data.md` is locked and says run data is sparse per variable:
  `unified_time` is the union, while each variable has its own paired `times` and
  `values`.
- `review/PR_REVIEW_WORKFLOW.md` already exists and describes the repo's review
  artifact format. Goal agents should also dispatch an Opus PR review loop.

Verified current implementation:

- Present: `Measurement`, `MeasurementRaw`, `MeasurementNormalized`,
  `MeasurementType`, `MetricRevision`, `MetricMapping`, `Run`, `RunEvent`,
  `DataSource`, `IngestionJob`, `AuditLog`, and `RunMetric`.
- Present: staged ingestion pipeline with parse, normalize, validate, curate, and
  data-source reprocess behavior.
- Present: metric resolver, unit normalization, quality vocabulary enforcement,
  audit logging, and backend-backed comparison chart/table UI.
- Missing: `CurationAction`, `CorrectionService`, curation API routes, mapping
  review API routes, sample/assay models, process phase model, persisted analysis
  artifact models, and async worker execution.
- Current query debt: run data, comparison, file data, interpolation, and
  analysis still group or filter public measurements using
  `measurement_metadata["variable_name"]`; they should join `MeasurementType`
  and use `measurement_type_id`/metric code as authoritative identity.

Corrections to the attached draft:

- The comparison UI is no longer merely a shell. Treat it as backend-backed and
  upgrade it in place rather than "promoting" it from placeholder state.
- The repo already has ingestion job models and reprocess endpoints. The async
  worker issue should build on this, not invent job state from scratch.
- Use the repo verification matrix in `docs/verification-commands.md`. The
  frontend README and CI prefer Bun where documented, while many docs still show
  `npm run ...`. Issue bodies below allow either `bun run` or `npm run` when the
  local environment only has one available, but PRs should report what actually
  ran.
- Several old open issues overlap this plan, especially `#173`, `#174`, `#175`,
  `#176`, `#177`, `#181`, `#184`, and `#188`. When filing the queue, update or
  link existing equivalent issues instead of creating duplicate work items.
- The attached draft's "metric version lineage on measurements" is useful for
  reproducibility, but it is an expansion of the current locked metric identity
  contract, which says historical measurement rows continue pointing at mutable
  `MeasurementType` in v1. Keep this as a narrow, nullable lineage field issue
  and do not replace `MetricRevision` or create a second metric-version system.

## Milestone and Labels

Create the milestone:

```text
v0.1-core-data-trust
```

Create missing labels if they do not already exist. Existing labels such as
`agent-ready`, `status:ready`, and `wave:*` may remain, but this queue should use
the explicit goal labels below so the dispatcher can select work deterministically.

```text
goal-ready
goal-blocked
goal-active
area:backend
area:frontend
area:data-model
area:docs
area:analytics
area:ingestion
risk:migration
risk:contract
```

Filed GitHub queue (**historical — superseded by the Execution Order in issue
#286 after the 2026-05-13 review**. Kept here for traceability only.):

| Queue | Issue | URL |
| --- | --- | --- |
| 0 | `[coordination] v0.1 core data trust implementation queue` | https://github.com/sophieships/fermplot-redesign/issues/286 |
| 1 | `Implement CurationAction model and CorrectionService` | https://github.com/sophieships/fermplot-redesign/issues/173 |
| 2 | `Add curation API endpoints` | https://github.com/sophieships/fermplot-redesign/issues/174 |
| 3 | `Add nullable metric lineage fields to normalized and curated measurements` | https://github.com/sophieships/fermplot-redesign/issues/287 |
| 4 | `Refactor public measurement queries to use MeasurementType identity` | https://github.com/sophieships/fermplot-redesign/issues/288 |
| 5 | `Implement mapping review API endpoints` | https://github.com/sophieships/fermplot-redesign/issues/289 |
| 6 | `Add remap_metric correction and reprocessing flow` | https://github.com/sophieships/fermplot-redesign/issues/290 |
| 7 | `Add frontend curation and mapping review surfaces` | https://github.com/sophieships/fermplot-redesign/issues/291 |
| 8 | `Add Sample and AssayResult models` | https://github.com/sophieships/fermplot-redesign/issues/292 |
| 9 | `Add ProcessPhase and event anchor primitives` | https://github.com/sophieships/fermplot-redesign/issues/293 |
| 10 | `Persist AnalysisRun and AnalysisResult` | https://github.com/sophieships/fermplot-redesign/issues/294 |
| 11 | `Refactor growth, yield, productivity, and peak analyses` | https://github.com/sophieships/fermplot-redesign/issues/295 |
| 12 | `Upgrade scientific comparison` | https://github.com/sophieships/fermplot-redesign/issues/296 |
| 13 | `Move ingestion execution behind a worker/job runner` | https://github.com/sophieships/fermplot-redesign/issues/297 |
| 14 | `Add performance indexes and query hardening` | https://github.com/sophieships/fermplot-redesign/issues/298 |
| 15 | `Promote or quarantine placeholder UI surfaces` | https://github.com/sophieships/fermplot-redesign/issues/299 |
| 16 | `Cut v0.1 schema baseline and release-readiness docs` | https://github.com/sophieships/fermplot-redesign/issues/300 |

Issue filing report: `/tmp/fermplot-v01-issue-filing-report.md`.

## Master `/goal` Dispatcher Prompt

The prompt above the working session is the authoritative dispatcher. The earlier
prompt that lived here was superseded on 2026-05-13. Do **not** treat any prompt
embedded inside this file as a live instruction; if a goal agent finds a conflict
between this file and the prompt it was launched with, the launch prompt wins.

Authoritative state lives in:

1. The execution order in issue #286.
2. The body of the issue currently being implemented.
3. The hard rules listed in #286's "Operating rules for goal agents" section.

## Operating Rules for Goal Agents

- Start every PR from clean, updated `main`.
- Do not silently expand scope. File follow-up issues for discoveries.
- Do not add direct measurement mutation endpoints that bypass
  `CorrectionService`.
- Do not mutate `MeasurementRaw` except during explicit data-source deletion or
  documented development reset. Reprocessing should create fresh raw/normalized/
  curated rows through the pipeline.
- Do not replace `MetricRevision` with another metric-version system.
- Preserve sparse response contracts for run data and comparison.
- For frontend work, use backend-backed endpoints and Zod validation. Remove or
  clearly quarantine placeholders that imply nonexistent backend behavior.
- Every PR must include verification output. If a command cannot run locally,
  explain why and provide the narrower command that did run.
- Every PR must run the Opus PR review loop described in the master prompt.

## Issue Filing Rules

When creating the GitHub queue:

1. Create the milestone and labels above if missing.
2. Search open issues for equivalent work before creating a new issue.
3. If an equivalent issue exists, update it with this plan's body, labels, and
   milestone instead of duplicating it.
4. If an older issue is related but not equivalent, create the new issue and link
   the older issue under "Related existing issues".
5. Add the tracking issue first, then file child issues in the order below.
6. Add concrete issue numbers back into the tracking issue dependency list.

Likely existing issue links to evaluate:

- `#173` for `CurationAction`
- `#174` for curation/audit APIs
- `#175` for bulk/comparison curated reads
- `#176` for comparison time alignment anchors
- `#177` for derived metrics/versioning
- `#181` for offline assay modeling
- `#184` for export bundle behavior
- `#188` for future change control workflow

## Issue Queue

> **Superseded by the body of each GitHub issue.** As of 2026-05-13 the
> per-issue scope blocks that previously lived in this section were rewritten
> directly into the issue bodies (#286, #294-#300, plus refactor issues
> #312, #313, #314, #316, #317). The issue body is the single source of truth
> for that issue. Reading the historical scope text below in addition to a
> rewritten issue body is dissonant; **do not do it**. This section is kept
> blank intentionally — consult the GitHub issue.

## PR Body Template

Every implementation PR should include:

~~~markdown
## Summary

- What changed
- Which issue this closes

## Contract compliance

- Public read surface:
- Metric identity:
- Curation/correction:
- Migration/data preservation:
- Sparse time-series contract:

## Verification

Commands run:

```bash
...
```

Results:

```text
...
```

## Migration notes

- ...

## Screenshots or API examples

If frontend/API behavior changed.

## Follow-up issues

- #...

## Review loop

- Opus `/pr-review-toolkit:review-pr` run:
- Valid blockers fixed:
- Remaining accepted risk:
~~~
