# Pilot catalogue review

`make pilot-catalogue` reads the explicitly configured `MIGRATION_DATABASE_URL`
in one bounded, repeatable-read, read-only transaction. It prints a JSON snapshot
of the global metrics, units, aliases, species and species parts, with a stable
`catalogue_digest`.
The command never changes catalogue definitions or workspace observations.

Review the relevant metric meanings, basis, method, exact unit ratios, aliases, and
species definitions. Supply a JSON plan with these fields:

- `schema_version`: integer `2`.
- `expected_catalogue_digest`: the digest from the inspected snapshot.
- `reviewer` and `reviewed_at`: the actual reviewer and a timezone-qualified instant.
- `metrics`: an explicit list of metric approvals. Each names `metric_id`,
  `canonical_unit_id`, `absent_unit` (`withhold` or `adopt_canonical`),
  `source_unit_ids`, and a nonblank `rationale` that records why the absent-unit rule
  holds for the metric. Optional `conversions` contain `source_unit_id`,
  decimal-string `input_value` and independently determined decimal-string
  `expected_value`.

Every approval names the metric's canonical unit, the snapshot's `default_unit_id`. A plan carrying `dimensionless` is
refused with `dimensionless_approval_removed`, naming the approval and the value. Do not
infer molecular mass, dissolved-oxygen basis, wet/dry corrections or dilution from
compatible dimensions.

A registration written under schema version `1` stays stored and audited, but reads as
inactive: response work refuses with `pilot_plan_inactive` until a schema-2 plan is
registered and activated.

Validate with `make pilot-catalogue CATALOGUE_ARGS='--plan /absolute/path/plan.json'`.
The command reports the pinned definitions, approval digest and concrete issues,
and exits nonzero when the supplied approval does not pass. Any change to metric,
unit, alias, species or species part content invalidates the inspected digest. Plans
reviewed against a digest that predates species definitions need a fresh inspection
and review. Keep the snapshot, actual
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
catalogue epoch last and stores one immutable `pilot_catalogue_registrations` row per
plan digest and epoch. The registration stores the digest of the full inspected catalogue
and the digest of the approved rows. Each new row has a strict global audit entry naming
the operator.
`--activate` points the singleton `active_pilot_catalogue_plan` row at the registration
and advances its control revision when the active registration changes. There is no HTTP
route for this and no seeded plan. The command exits nonzero and writes nothing when
validation finds issues. To recover a stale plan, see "Pilot plan and rate results" in the
[bootstrap guide](empty-database-bootstrap.md#5-settings).

## Absent units

pH and OD600 sources usually report no unit. Ingestion then records the metric's
canonical unit as an assumed default (`unit_origin: metric_default`), and the observation
is withheld with `reported_unit_missing` unless the active plan approves the metric with
`absent_unit: adopt_canonical`. An adopted observation is admitted only when its mapping
is exact or confirmed; an unconfirmed fuzzy mapping stays `mapping_unconfirmed`
([contract](../contracts/scientific-unit-evidence.md)).

Give pH and OD600 their canonical units first: on a catalogue whose `ph` and `od_600`
carry unit `1`, [canonical-unit-plan-20261027.json](canonical-unit-plan-20261027.json)
replaces it with `pH` and `AU` through its `replaces` entries. It refuses any other
current unit. Then approve the two metrics with the IDs from the snapshot:

```json
{"metric_id": "<ph id>", "canonical_unit_id": "<pH id>", "absent_unit": "adopt_canonical", "source_unit_ids": ["<pH id>"], "rationale": "pH is its own scale; a pH column that names no unit reports pH."}
{"metric_id": "<od_600 id>", "canonical_unit_id": "<AU id>", "absent_unit": "adopt_canonical", "source_unit_ids": ["<AU id>"], "rationale": "OD600 is an absorbance; a column that names no unit reports AU. Dilution and path length are not recorded, so values compare only within one instrument and protocol."}
```

Every other metric is approved with `absent_unit: withhold`, and its rationale says why a
missing unit cannot be assumed:

| Metrics | Why a missing unit stays withheld |
| --- | --- |
| Concentrations (`glucose`, `product_concentration`, `acetate_conc`, `ammonia_conc` and the other `_conc` metrics) | Sources report mass and molar bases on several scales; the scale is not knowable from the header. |
| Percent metrics (`do`, `co2_percent`, `o2_percent`, `viability_percent`, `yield`) | A percent can be a fraction or a percentage of different references; `%` is not `1`. |
| `foam_proxy` | It has no canonical unit, so it cannot be approved. |
| Everything else | Its canonical unit is one of several a source may use. |

Keep the plan's other approvals, set `reviewer` and `reviewed_at` for this review,
validate, then register and activate it with the commands above. Activation replaces
the previously active registration. Changing a metric's `absent_unit` changes the plan,
so retained response results report `plan_changed` until recomputed; no observation is
reprocessed.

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
