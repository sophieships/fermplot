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

## Registering and activating a reviewed plan

A validated plan admits scalar work only after it is registered on the host:

```sh
make pilot-catalogue CATALOGUE_ARGS='--plan /absolute/path/plan.json --register --actor "Operator name"'
make pilot-catalogue CATALOGUE_ARGS='--plan /absolute/path/plan.json --activate --actor "Operator name"'
```

Registration validates the plan again inside one bounded transaction, fences the shared
catalogue epoch last and writes an immutable `pilot_catalogue_registrations` row with a
strict global audit entry naming the operator. `--activate` also points the singleton
`active_pilot_catalogue_plan` row at the registration and advances its control revision.
An identical plan reuses its registration. There is no HTTP route for this and no seeded
plan; the command exits nonzero and writes nothing when validation finds issues. Any
catalogue change stales every registration; review, register and activate again.

## Approving pH and OD600 as unitless

pH and OD600 sources usually report no unit, so their observations are withheld with
`reported_unit_missing`. A workspace admin can confirm a run's withheld pH or OD600
observations from its Data tab, but only for metrics the active plan approves as
dimensionless; the tab offers no review for any other metric
([contract](../contracts/scientific-unit-evidence.md)). To allow it, the reviewing
scientist adds one approval per metric to the deployment's plan, with the metric IDs
from the snapshot:

```json
{"metric_id": "<ph id>", "canonical_unit_id": null, "dimensionless": true, "source_unit_ids": [], "rationale": "pH is a logarithmic activity scale with no unit."}
{"metric_id": "<od_600 id>", "canonical_unit_id": null, "dimensionless": true, "source_unit_ids": [], "rationale": "OD600 is an absorbance, a ratio with no unit."}
```

Both metrics must be active, reviewed and numeric, with no default unit; validation
reports `metric_unavailable` or `canonical_target_mismatch` otherwise. Keep the plan's
other approvals, set `reviewer` and `reviewed_at` for this review, validate, then
register and activate it with the commands above. Activation replaces the previously
active registration.

A deployment that applied [canonical-unit-plan-20261014.json](canonical-unit-plan-20261014.json)
gives both metrics the default unit `1`. Their approvals then name that unit instead:

```json
{"metric_id": "<ph id>", "canonical_unit_id": "<unit 1 id>", "dimensionless": false, "source_unit_ids": ["<unit 1 id>"], "rationale": "pH: canonical unit 1."}
```

Observations reported in unit `1` are admitted. Observations that report no unit stay
withheld as `reported_unit_missing`, and the Data tab no longer offers the unitless
review for these metrics, because the plan no longer approves them as dimensionless.
Unitless reviews recorded before the change no longer admit their rows.

## Activating rate results

`rate:v1` responses need a reviewed rate-unit pin and a rate approval in the active plan.
`python -m app.db.rate_activation --actor "Operator" --reviewer "Reviewer"` stages all of it
in one transaction and prints a report; it commits only with `--apply`:

- creates the root unit `1/h` when absent (audited);
- pins `g/L/h` as the slope of `g/L` per native hour and `1/h` as a log-linear slope per
  native hour, through the guarded relation writer;
- registers and activates a copy of the active plan that adds linear `g/L` to `g/L/h`
  approvals for product_concentration, penicillin_conc, glucose, glycerol_conc,
  lactose_conc and methanol_conc, and log-linear to `1/h` approvals for dry_cell_weight,
  viable_cell_density and od_600. The rationales record that fed-batch rates are apparent
  rates (dC/dt includes feed dilution) and that a log fit holds only over the exponential
  window with positive values.

It refuses when no plan is active, when the active plan already carries rate approvals,
when a linear metric is approved at a unit other than `g/L`, or when any metric's unit
evidence fingerprint would change. Earlier registrations and stored values are kept.
The run holds the active-plan row and the unit tables locked until it ends, so response
admissions and publications wait for it. Activation advances the catalogue epoch and
replaces the active plan, so retained response results report `catalogue_changed` and
`plan_changed` until their responses are recomputed.
