# ADR-0007: Each channel has one acquisition, each assay result has an assay acquisition, and a bulk load uses the same code as an upload

## Problem

The corpus loader is the script that loads synthetic runs in bulk. It wrote runs,
samples and assay results with its own code, and the checks of an upload did not cover
that code. On alpha, the test deployment of the team, it caused two faults
(`docs/evidence/2026-10-24-architecture-assessment.md`, checks A3 and A4):

- It gave every assay result the acquisition of a time-series channel: 71,745 assay
  results, and 0 assay acquisitions.
- It wrote 540 runs as `completed` with no audit entry for the change.

The database checked the acquisition of each reading. It did not check the acquisition
of an assay result.

The data model also allowed an acquisition that takes only part of a channel. No code
made one.

## Decision

- **One acquisition for each channel.** Each channel of a time-series source has one
  acquisition, and the acquisition holds the whole channel.
- **Assay acquisitions.** Manual and imported assay results use assay acquisitions.
  Each manual result has its own acquisition with no source. A new assay projection
  of a time-series reading must carry the reading's acquisition, segment and origin.
- **One code path.** The corpus loader writes time series and assay results through
  the ingestion pipeline. It uses the same audited status move as an upload.

Rule: `docs/contracts/source-interpretation.md`, "Duplicate timestamps and acquisition identity", and `backend/app/db/corpus/loader.py`.

## Rejected options

- **Keep the code of the loader.** It was the one program that the checks did not
  cover. Of the 73 checks of the data on alpha, two found faults, and the loader caused
  this one (A4). The other was 12 gaps in the numbers of the audit entries (AU7).
- **Let an assay result use the acquisition of a time-series channel.** fermPlot
  shows the observations of one acquisition together. The assay results of a sample
  would then appear with the readings of a probe, and a response could not tell them
  apart.
- **Add acquisitions that take part of a channel.** No instrument needs one. fermPlot
  can add them when an instrument does.

## What would show it wrong

- After a corpus load, an imported assay result is on a time-series acquisition.
- A run that the corpus loader made has no audit entry for its change to `completed`.
- A full corpus load exceeds the time limit of `make ci-scale`, because the code of an
  upload checks each row. Then the loader needs a faster way to load readings only,
  and each such load stores a receipt.

## Cost to reverse

Low for the code: one module holds the code of the loader. A change to the acquisition
rules needs a database migration and a reload of the loaded data.
