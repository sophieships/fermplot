# ADR-0007: An acquisition is one whole channel, an assay result has an assay acquisition, and a loader uses the product writers

## Problem

The corpus loader is the script that loads synthetic runs in bulk. It wrote runs, samples,
assay results and their segments with its own code. On alpha it put every assay result on
the acquisition of a time-series channel: 71,745 assay results, and 0 assay acquisitions.
It also wrote
540 runs as `completed` with no audit entry for the change. The database checked the
acquisition of each reading, but not the acquisition of an assay result
(`docs/evidence/2026-10-24-architecture-assessment.md`, invariants A3 and A4).

## Decision

- **Whole-channel acquisitions.** Each channel of a time-series source has one
  acquisition. A segment always supplies a whole channel, never part of one.
- **Assay acquisitions.** An assay result that does not point to a reading belongs to an
  assay acquisition, and the database enforces this. A manually entered assay result has
  its own acquisition, with no source and no segment.
- **One set of writers.** A loader writes through the same writers as an upload. Thus a
  loaded run passes the same checks and has the same audit entries as an uploaded run.

Rule: `docs/contracts/source-interpretation.md`, "Acquisition identity", and
`docs/contracts/ingestion-worker.md`, "Corpus loader".

## Rejected options

- **Keep the loader as a writer with its own code.** It was the one writer that the
  checks did not cover. It caused the only violation that the 73 invariant checks on
  alpha found.
- **Let an assay result use a time-series acquisition.** An acquisition would then not
  identify one stream of observations. The assay of a sample and the channel of a probe
  would share an identity that they do not share in the lab.
- **Add segments that supply part of a channel.** No instrument needs one. The shape can
  grow when an instrument does.

## What would show it wrong

- After a corpus load, an assay result is on a time-series acquisition.
- A run that the corpus loader made has no audit entry for its change to `completed`.
- A full corpus load does not fit the time budget of `make ci-scale`, because the product
  writers check each row. Then the loader needs a separate bulk path for readings only,
  admitted by a receipt.

## Cost to reverse

Low for the code: the writes of the loader are in one module. A change to the
acquisition rules needs a database revision and a reload of the loaded data.
