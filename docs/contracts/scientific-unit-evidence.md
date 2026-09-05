# Scientific source-unit evidence

Accepted implementation contract, 2026-09-05. Acquisition identity, source-unit
evidence and pilot catalogue approval are separate requirements.

New normalization generations record `norm_metadata.scientific_unit_evidence`
with schema version 1, the scientific catalogue fingerprint, actual mapping and
confirmation state, metric/version, reported/effective/canonical unit IDs and the
persisted unit-resolution state. Existing conversion-rule and default-assumption
metadata remain intact. No historical row receives this creation evidence by backfill.

`services.scientific_eligibility.measurement_ineligibility_reason` supplies the shared
SQL primary unit-exclusion reason. Readers outer-join normalization lineage and count
exclusions before reduction. It accepts matching creation evidence or an explicit
generation-pinned historical review; absent, unresolved, incompatible, assumed and
contradictory units stay ineligible. Numeric availability and quality are separate
filters and cannot decide which acquisition qualifies.

A historical review occupies the owned curated row's
`metadata.scientific_unit_review`. It records schema version 1, decision
`safe|withheld|unresolved`, normalized/metric/unit IDs, catalogue fingerprint and
the immutable repair-manifest digest. Safe reviews require the same current
catalogue and generation; withheld decisions cannot become safe through a quality
filter. Explicit dimensionless approval additionally sets `dimensionless: true` and
requires absent reported/effective units with no substituted default. Missing units
alone never establish dimensionless meaning.

Only a verified, scoped operator apply may create this review evidence. It preserves
curated corrections, checks pinned assumptions, advances affected run revisions and
stages required audit atomically. Current mapping edits or an enqueued repair cannot
approve an older generation. Replayed metadata from another normalized row does not
carry approval into a replacement generation.

The existing `scientific_catalog_fingerprint` remains unchanged: chart evidence pins
metric and unit content; the pilot validator separately freezes aliases and the full
reviewed catalogue. Changing a stored unit/metric definition invalidates creation and
safe-review evidence conservatively. These checks do not enable an unapproved pilot
metric or replace retained input and publication fences.
