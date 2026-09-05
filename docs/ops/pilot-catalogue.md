# Pilot catalogue review

`make pilot-catalogue` reads the explicitly configured `MIGRATION_DATABASE_URL`
in one bounded, repeatable-read, read-only transaction. It prints a JSON snapshot
of the global metrics, units and aliases, with a stable `catalogue_digest`.
The command never changes catalogue definitions or workspace observations.

Review the relevant metric meanings, basis and method together with their exact
unit ratios and aliases. Supply a JSON plan with these fields:

- `schema_version`: integer `1`.
- `expected_catalogue_digest`: the digest from the inspected snapshot.
- `reviewer` and `reviewed_at`: the actual reviewer and a timezone-qualified instant.
- `metrics`: an explicit list of metric approvals. Each names `metric_id`,
  `canonical_unit_id`, `dimensionless`, `source_unit_ids`, and a nonblank `rationale`.
  Optional `conversions` contain `source_unit_id`, decimal-string `input_value`
  and independently determined decimal-string `expected_value`.

An absent canonical target requires explicit dimensionless approval and cannot
also approve unit-bearing sources. Do not infer molecular mass, dissolved-oxygen
basis, wet/dry corrections or dilution from compatible dimensions.

Validate with `make pilot-catalogue CATALOGUE_ARGS='--plan /absolute/path/plan.json'`.
The command reports the pinned definitions, approval digest and concrete issues,
and exits nonzero when the supplied approval does not pass. Any change to metric,
unit or alias content invalidates the inspected digest. Keep the snapshot, actual
reviewed plan and validation report together outside the repository.

Reviewer identity is an operator assertion, not an authentication grant. Passing
validation establishes the supplied catalogue checks; it does not prove historical
source units, repair old curated values, enable a scientific capability, or replace
the publication fence and retained evidence required by the scientific workbench.
