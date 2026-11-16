# ADR-0007: Whole-channel acquisitions, assay results on assay acquisitions, one set of writers

Date: 2026-10-24, revised 2026-11-09 (#1981) and 2026-11-15 (#1984). Status: delivered.

## Context

An **acquisition** is the identity of one whole channel of one source on one run; every
observation belongs to exactly one. A **segment** is the part of one source that feeds one
acquisition. A time-series source yields one acquisition per parser column, and its
segment has the kind `whole_channel`. An assay upload or a manual entry yields an **assay
acquisition** through a segment of the assay's own source (`services/acquisitions.py`,
`services/sample_writes.py`; `docs/contracts/source-interpretation.md`). The database
guards raw rows: a raw row's segment must be a parser column on a time-series source
(invariant A3 in `docs/evidence/2026-10-24-architecture-assessment.md`, 0 violations). It
has no such trigger on `assay_results`.

Alpha shows the gap. The corpus loader copied the time-series
segment's acquisition onto every assay result it wrote. Invariant A4 counted 71,745
violations, 100 % of alpha's assay results, with 0 assay acquisitions and 0 assay segments.
The **corpus loader** (`db/corpus/loader.py`) is the script that bulk-loads synthetic
runs. It wrote the three measurement layers by calling the ingestion pipeline
(`IngestionPipeline(db).run`), and wrote runs, events, phases, samples, assay results and
the assay columns' segments itself, inserting each run as `completed` with no audit row
(540 corpus runs, 0 status-transition audit rows). The
`explicit_segment` mapping policy had no product caller. All 13,016 acquisitions had the
identity status `recorded`.

## Decision

- `whole_channel` stays the only time-series acquisition shape.
- An assay result sits on an assay acquisition through an `assay_results` segment of its own
  source. The database enforces it with the same trigger shape as the raw-row guard
  (revision 0084). A projection, an assay row that names its curated measurement, carries
  that measurement's acquisition instead.
- The corpus loader (`db/corpus/loader.py`) writes through the product writers: the
  ingestion pipeline for generations, `publish_run_status` for the run's move from `draft`
  to `completed`, and the assay upload path (`IngestionPipeline(db).run_assay`, which
  writes through `sample_writes`) for samples and assay results. A corpus run then carries
  the same audit rows as an uploaded one. The loader inserts its run, events and phases
  itself and keeps its own transaction fence, the point where it commits one loaded entry.
- The loader writes a run's assay columns as an assay upload of their own, a second source
  on the run whose file sits beside the corpus CSV in retained storage. A column that
  reports no unit stays a time-series channel only, because an assay upload refuses a
  result without a unit.
- Alpha's existing assay rows are not repaired in place. Alpha is rebuildable and is
  reloaded with the corrected loader.

## Rejected alternatives

- **Keep the loader as a privileged direct writer.** It is the one writer outside every
  guard, and it produced the only data-integrity violation found in 73 invariant checks.
- **Relax the contract so an assay may sit on a time-series acquisition.** The acquisition
  would stop being an observation identity: a sample's assay and a sensor's channel would
  share an identity they do not share in the lab.
- **Add `explicit_segment` acquisitions for future instruments now.** No caller; the
  vocabulary can grow when an instrument needs it.

## What would show it wrong

- Invariant A4 after a corpus load: it must be 0 and stay 0 under the trigger.
- A3 holding at 0 while A4 rises would mean the trigger shape does not transfer to assay
  rows. The fix is in the trigger, not the decision.
- The loader's per-entry time after moving onto the writers, measured by `make ci-scale`.
  The writers add per-row authority checks. If a corpus load no longer fits the scale
  budget (the time a full corpus load may take), the loader keeps a bulk path for the
  three measurement layers only, admitted by a receipt.

## Reversibility

Low for alpha's data, since it is a reload. High for the code, since the loader's direct
writes are one module.
