# ADR-0007: Whole-channel acquisitions, assay results on assay acquisitions, one set of writers

Date: 2026-10-24. Status: decided; the loader change and the assay trigger are not yet
delivered, and alpha's assay lineage needs a repair or reload first (decision for Sophie,
default below).

## Context

An acquisition is the unit of observation identity: a time-series source yields one
acquisition per parser column (`whole_channel`), and an assay upload or manual entry yields
an assay acquisition through a segment of the assay's own source
(`services/acquisitions.py`, `services/sample_writes.py`;
`docs/contracts/source-interpretation.md`). The database guards raw rows (a raw row's
segment must be a parser column on a time-series source: probe A3, 0 violations) but has no
such trigger on `assay_results`.

Alpha shows the gap. The corpus loader (`db/corpus/loader.py`) copies the time-series
segment's acquisition onto every assay result it writes: probe A4 counts 71,745
violations, 100 % of alpha's assay results, with 0 assay acquisitions and 0 assay segments.
The loader also writes runs, events, acquisitions, segments and all three measurement
layers directly, with no audit row (540 corpus runs, 0 status-transition audit rows), and
the `explicit_segment` acquisition kind has no product caller (alpha: 13,016 acquisitions,
all `recorded`).

## Decision

- `whole_channel` stays the only time-series acquisition shape (merged DM-7).
- An assay result sits on an assay acquisition through an `assay_results` segment of its
  own source. The database enforces it with the same trigger shape as the raw-row guard.
- The corpus loader writes through the product writers: `sample_writes` for samples and
  assay results, the ingestion pipeline for generations, and the run command handlers for
  lifecycle, so a corpus run carries the same audit rows as an uploaded one. The loader
  keeps its own transaction fence per entry; it does not keep its own row-building code.
- Default for Sophie: alpha's 71,745 assay results are reloaded from the corpus through the
  product writers rather than repaired in place, because alpha is synthetic-only and a
  repair would have to invent 541 assay acquisitions and segments that the loader should
  have created. The trigger is added `NOT VALID` first and validated after the reload.

## Rejected alternatives

- **Keep the loader as a privileged direct writer.** It is the one writer outside every
  guard, and it produced the only data-integrity violation found in 73 probes.
- **Relax the contract so an assay may sit on a time-series acquisition.** It would make the
  acquisition useless as observation identity: a sample's assay and a sensor's channel
  would share an identity they do not share in the lab.
- **Add `explicit_segment` acquisitions for future instruments now.** No caller; the
  vocabulary can grow when an instrument needs it.

## What would show it wrong

- Probe A4 after the reload: must be 0 and stay 0 under the trigger.
- Probe A3 holding at 0 while A4 rises would mean the trigger shape does not transfer to
  assay rows; the fix is in the trigger, not the decision.
- The loader's per-entry time after moving onto the writers, measured by `make ci-scale`.
  The writers add per-row authority checks; if a corpus load no longer fits the scale
  budget, the loader keeps a bulk path for the three measurement layers only, admitted by
  a receipt.

## Reversibility

Low for alpha's data (a reload), high for the code (the loader's direct writes are one
module).
