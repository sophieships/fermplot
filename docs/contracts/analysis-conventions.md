# Conventions

Each deployment stores its organization's analysis conventions in
`analysis_convention_versions`. The highest version number is current. The database
refuses updates and deletes on version rows.

Version 1 records the confidence level of 0.95 and power of 0.80. Version 2 adds the
relative spread advisory for [balance assay repeats](retained-scientific-inputs.md#balance-input-manifests-2026-12-07).
Both rows use document schema 1. Each row stores the digest of
its canonical JSON document, the reason for the version, its author, and its creation time.

Signed-in users can read the current version at `GET /api/analysis-conventions` or a
specific version at `GET /api/analysis-conventions/{version}`. An unknown version
returns `404`.

An experiment pins the current version in its first [analysis plan revision](analysis-plan.md).
The pin changes only when an authored revision adopts the current version.
The [Effects read](study-effects.md#the-experiment-read) takes its confidence level
and power from that pinned version. It refuses to fit an experiment without a plan revision.

A downgrade from balance manifests preserves a convention version 2 row used by an
analysis plan. It restores the document supported by the earlier release. Re-upgrade
restores the repeat advisory on the same version ID.
