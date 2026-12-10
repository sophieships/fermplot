# Pilot catalog review

`make pilot-catalogue` reads the explicitly configured `MIGRATION_DATABASE_URL`
in one bounded, repeatable-read, read-only transaction. It prints a JSON snapshot
of the global metrics, units, aliases, species and species parts, with a stable
`catalogue_digest`.
The command never changes catalog definitions or workspace observations.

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

Every approval names the metric's canonical unit, the snapshot's `default_unit_id`.
The command refuses a plan carrying `dimensionless` with `dimensionless_approval_removed`.
It names the approval and the value. Do not
infer molecular mass, dissolved-oxygen basis, wet/dry corrections or dilution from
compatible dimensions.

A registration under schema version `1` stays stored with its audit entry, but
fermPlot treats it as inactive. Response work refuses with `pilot_plan_inactive`
until an operator registers and activates a schema-2 plan.

Validate with `make pilot-catalogue CATALOGUE_ARGS='--plan /absolute/path/plan.json'`.
The command reports the pinned definitions, approval digest and concrete issues,
and exits nonzero when the supplied approval does not pass. Any change to metric,
unit, alias, species or species part content invalidates the inspected digest. Plans
reviewed against a digest that predates species definitions need a fresh inspection
and review. Keep the snapshot, actual
reviewed plan and validation report together outside the repository.

The operator asserts the reviewer's identity. This assertion grants no authentication.
Passing validation establishes that the supplied catalog checks pass. It does not
prove historical source units, repair old curated values, or enable a scientific
capability. The scientific workbench still requires the guard for saving results
and the retained evidence.

## Registering and activating a reviewed plan

A validated plan admits scalar work only after an operator registers it on the host:

```sh
make pilot-catalogue CATALOGUE_ARGS='--plan /absolute/path/plan.json --register --actor "Operator name"'
make pilot-catalogue CATALOGUE_ARGS='--plan /absolute/path/plan.json --activate --actor "Operator name"'
```

The register command validates the plan again inside one bounded transaction. It locks
the shared catalog epoch last. It stores one immutable `pilot_catalogue_registrations`
row per plan digest and epoch. The registration stores the digest of the full inspected
catalog and the digest of the approved rows. Each new row has a strict global audit
entry naming the operator.

`--activate` points the singleton `active_pilot_catalogue_plan` row at the registration
and advances its control revision when the active registration changes. There is no HTTP
route for this and no seeded plan. The command exits nonzero and writes nothing when
validation finds issues. To recover a stale plan, see "Pilot plan and rate results" in the
[bootstrap guide](empty-database-bootstrap.md#5-settings).

## Absent units

pH and OD600 sources usually report no unit. Ingestion then records the metric's
canonical unit as an assumed default (`unit_origin: metric_default`). fermPlot
withholds the observation with `reported_unit_missing` unless the active plan approves
the metric with `absent_unit: adopt_canonical`. It admits an observation with an adopted
unit only when the mapping is exact or someone confirms it. An unconfirmed fuzzy mapping
stays `mapping_unconfirmed`
([metric identity contract](../contracts/metric-identity.md#scientific-admission-gates)).

Give pH and OD600 their canonical units first. This plan applies when the catalog lists
unit `1` for `ph` and `od_600`. The plan
[canonical-unit-plan-20261027.json](canonical-unit-plan-20261027.json) replaces that unit
with `pH` and `AU` through its `replaces` entries. It refuses any other current unit.
Then approve the two metrics with the IDs from the snapshot:

```json
{"metric_id": "<ph id>", "canonical_unit_id": "<pH id>", "absent_unit": "adopt_canonical", "source_unit_ids": ["<pH id>"], "rationale": "pH is its own scale; a pH column that names no unit reports pH."}
{"metric_id": "<od_600 id>", "canonical_unit_id": "<AU id>", "absent_unit": "adopt_canonical", "source_unit_ids": ["<AU id>"], "rationale": "OD600 is an absorbance; a column that names no unit reports AU. Dilution and path length are not recorded, so values compare only within one instrument and protocol."}
```

The reviewer approves every other metric with `absent_unit: withhold`. Its rationale
explains why nobody can assume a unit when the source omits it:

| Metrics | Why a missing unit stays withheld |
| --- | --- |
| Concentrations (`glucose`, `product_concentration`, `acetate_conc`, `ammonia_conc` and the other `_conc` metrics) | Sources report mass and molar bases on several scales; the scale is not knowable from the header. |
| Percent metrics (`do`, `co2_percent`, `o2_percent`, `viability_percent`, `yield`) | A percent can be a fraction or a percentage of different references; `%` is not `1`. |
| `foam_proxy` | It has no canonical unit, so it cannot be approved. |
| Everything else | Its canonical unit is one of several a source may use. |

Keep the plan's other approvals, set `reviewer` and `reviewed_at` for this review,
validate, then register and activate it with the commands above. Activation replaces
the previously active registration. Changing a metric's `absent_unit` changes the plan.
Retained response results then report `plan_changed` until fermPlot recomputes them.
fermPlot reprocesses no observations.

## Activating rate results

`rate:v1` responses need a reviewed rate-unit pin and a rate approval in the active plan.
`python -m app.db.rate_activation --actor "Operator" --reviewer "Reviewer"` stages all of it
in one transaction and prints a report; it commits only with `--apply`:

- creates the root unit `1/h` when absent (audited);
- pins `g/L/h` as the slope of `g/L` per native hour and `1/h` as a log-linear slope per
  native hour, through the guarded relation writer;
- registers and activates a copy of the active plan. The copy adds linear `g/L` to `g/L/h`
  approvals for product_concentration, penicillin_conc, glucose, glycerol_conc,
  lactose_conc and methanol_conc. It also adds log-linear to `1/h` approvals for
  dry_cell_weight, viable_cell_density and od_600. The rationales record that fed-batch
  rates are apparent rates (dC/dt includes feed dilution). They also record that a log
  fit holds only over the exponential window with positive values.

The command refuses when no plan is active or when the active plan already carries rate
approvals. It also refuses if the plan approves a linear metric at a unit other than
`g/L` or if any metric's unit evidence fingerprint would change. The command keeps
earlier registrations and stored values.

The command locks the active-plan row and the unit tables until it ends. Response
admissions and transactions that save results wait for it. Activation advances the
catalog epoch and replaces the active plan. Retained response results then report
`catalogue_changed` and `plan_changed` until fermPlot recomputes their responses.
