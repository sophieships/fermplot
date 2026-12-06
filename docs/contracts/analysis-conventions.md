# Conventions

Each deployment stores its organization's analysis conventions in
`analysis_convention_versions`. The highest version number is current. The database
refuses updates and deletes on version rows.

Version 1 records the confidence level of 0.95 and power of 0.80. The version 1 document
schema requires both values and rejects unknown fields. Each row stores the digest of
its canonical JSON document, the reason for the version, its author, and its creation time.

Signed-in users can read the current version at `GET /api/analysis-conventions` or a
specific version at `GET /api/analysis-conventions/{version}`. An unknown version
returns `404`.

An experiment pins the current version in its first [analysis plan revision](analysis-plan.md).
The pin changes only when an authored revision adopts the current version.
The [Effects read](study-effects.md#the-experiment-read) takes its confidence level
and power from that pinned version. It refuses to fit an experiment without a plan revision.
