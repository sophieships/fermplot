# Run calibrations

## A calibration

A run owns at most one calibration per optical density metric. The calibration belongs
to the run's workspace and is deleted with the run.

`g_per_l_per_unit` gives grams of dry cell weight per liter of broth for each unit of
the metric's canonical unit, such as `AU` for `od_600`. The factor is already on a
broth basis, so no liquid fraction applies. A run without a declaration has no
calibration for that metric. Published values never supply a factor. The required
`note` states where the factor comes from. The declare command checks that the
catalog metric has quantity kind `optical_density`.

## Declare and remove

Workspace scientists use `PUT` and `DELETE` at
`/api/runs/{run_id}/calibrations/{metric_id}`. Both require `Idempotency-Key`.
Matching retries replay the original receipt. Both return `200` with a receipt
that gives kind `run`, the run ID and the resulting data revision.

`PUT` takes a positive, finite `g_per_l_per_unit` and a nonblank `note` of at
most 500 characters. The command stores the note as entered. An unknown metric or
one of another kind, a nonpositive factor or a blank note returns
`422 calibration_invalid` with `field` set to `metric_id`, `g_per_l_per_unit`
or `note`, respectively. An invalid request body, including a nonfinite factor
or an overlong note, returns a request validation error.

Declaring the same factor and note preserves the existing calibration and leaves
the data revision and audit log unchanged. Declaring different values replaces the
calibration with a new ID. A create, replacement or removal advances the run's data
revision exactly once and writes one audit row with the calibration ID. Replacement
records an UPDATE with the old and new declarations. A missing calibration on
`DELETE` or an invisible run on either command returns the generic `404 not_found`.

## Read

`GET /api/runs/{run_id}/calibrations` is available to workspace viewers. It returns
`calibrations` in metric code order, with the calibration ID, metric ID, code and
name, factor, note, actor name and declaration time. A run without calibrations
returns an empty list. An invisible run returns the generic `404 not_found`.

## Published range

`backend/app/db/seeds/od_dry_weight_factors.csv` holds published factors, each
with its citation and locator, checked against the source. The loader refuses
the file if a row lacks a citation or locator, has invalid factors, or repeats
a source and locator for the same organism, strain and instrument.

`GET /api/organisms/{organism_code}/dry-weight-factors` uses the organism
catalog's authentication and needs no workspace header. An unknown code
returns `404 organism_not_found`. A known code returns all its rows and the
lowest minimum, highest maximum and row count at 600 nm. With no rows at
600 nm, the range is null.

The calibration form shows this range and opens its sources for the dialog's
run organism.

## Use in balances

Yield and closure evaluators read calibrations for [biomass from optical density](scientific-specifications.md#biomass-from-optical-density-2026-12-02).

## Out of scope

The calibration stores a stated factor. Fitting a factor from paired observations
and correcting nonlinear optical density readings are outside this contract.

## Vessels and scale descriptors

A vessel belongs to the workspace selected by `X-Workspace-ID`. Several runs in that
workspace may name it. The database enforces the workspace match. The record gives
total volume in liters, tank inner and impeller diameters in meters, impeller type and
count, baffle count, sparger type and the ungassed power number for the installed
impeller configuration. A power number comes with its origin and a reference. Optional
equipment limits are air flow in L/min, agitation in RPM and head pressure in kPa.

Workspace viewers can read `GET /api/vessels` and `GET /api/vessels/{vessel_id}`. The
list takes `limit` and `cursor` and orders by creation time and ID, newest first. A
workspace scientist creates a record with `POST /api/vessels` and a required
`Idempotency-Key`. The receipt gives the new vessel ID and record revision. A scientist
replaces or deletes it with `PUT` or `DELETE` at `/api/vessels/{vessel_id}` and its
current `If-Match` ETag. Deletion returns `409 vessel_in_use` while any run names it.
After deletion the vessel ID returns `404 not_found`.

A scientist sets the link through `PUT /api/runs/{run_id}/vessel` with `vessel_id`. Null
clears it. A missing or invisible run or vessel returns `404 not_found`. A link change
advances that run's data revision. A change to a vessel advances the data revision of
each run that names it. The commands record an audit entry for each change and leave
the revisions unchanged on identical writes.

Run detail and its exported JSON give the vessel ID and each descriptor's value, unit
and inputs or a closed reason. Agitation and airflow each use the latest finite,
nonnegative reading from their single eligible acquisition after curation and default
quality selection. Multiple eligible acquisitions or coincident latest readings make
that input unavailable. Airflow reads the `airflow_lpm` metric. A volume flow converted
to molar units at ingestion is expressed again at its recorded volumetric reference.
A flow without a registered volumetric reference supplies neither gas descriptor.
Vvm uses the reported flow basis. Superficial gas velocity uses the volumetric flow
at vessel conditions. It multiplies the reported flow by
`(vessel temperature / reference temperature) × (reference pressure / vessel pressure)`,
using kelvins and absolute pressures. The temperature comes from one eligible
acquisition and is interpolated at the airflow reading's elapsed hour. The inputs
show that hour, the temperature in kelvins, the recorded flow basis, and the assumed
vessel pressure of 1 atm absolute (101,325 Pa). The descriptor returns
`no_temperature_channel` if the airflow hour is outside the temperature readings
or in a logging gap, or if the temperature is otherwise unavailable.

P/V uses working volume at the agitation reading's elapsed hour. Vvm uses working
volume at the airflow reading's elapsed hour. A fixed working volume on the run's gas
declaration takes precedence when present. Otherwise the run's volume declaration
supplies volume through the same reader used by off-gas rates. It takes positive
readings, interpolates within each eligible acquisition and refuses extrapolation,
gassed levels, and uncorrected reconstructed volume. Total vessel volume is equipment
capacity. Power and Reynolds number use a liquid density of 1,000 kg/m³ and Reynolds
number uses a dynamic viscosity of 0.001 Pa·s. The inputs identify these as water
defaults.

Let `N` be revolutions per second (RPM divided by 60), `D` the impeller diameter,
`T` the inner tank diameter, `Np` the declared ungassed power number, `ρ` liquid density
and `μ` dynamic viscosity. `V` is working volume and `Q` is volumetric air flow.

| Descriptor | Formula | Published basis |
| --- | --- | --- |
| Ungassed power (W) | `Np × ρ × N³ × D⁵` | [Oldshue (1966)][oldshue] and [Nienow (2006)][nienow] |
| Power per working volume (W/m³) | `P / V`, with `V` in m³ | [Oldshue (1966)][oldshue] |
| Impeller tip speed (m/s) | `π × N × D` | [Oldshue (1966)][oldshue] |
| Vvm | `Q / V`, with `Q` in L/min and `V` in L | [Nienow (2006)][nienow] |
| Superficial gas velocity (m/s) | `Q / (π × T² / 4)`, with `Q` in m³/s at vessel conditions | [Garcia-Ochoa and Gomez (2009), *Biotechnology Advances* 27(2), 153–176][garcia-ochoa-gomez] |
| Impeller Reynolds number | `ρ × N × D² / μ` | [Oldshue (1966)][oldshue] and [Nienow (2006)][nienow] |

The stored power number applies to the declared configuration as a whole. The
impeller count is recorded as equipment evidence.

At 37 °C and 1 atm, 2 NL/min referenced to 0 °C and 1 atm is 2.2709134 L/min
at vessel conditions. In a tank with a 0.13 m inner diameter, the superficial gas
velocity is 0.002851495824 m/s. With 2 L of working volume, vvm is 1.

The reasons are `no_vessel`, `no_agitation_channel`, `no_gas_flow_channel`,
`no_temperature_channel`, `no_power_number`, `no_working_volume` and `nonfinite_result`.
An unavailable input affects only the descriptors that require it. Each computed value
includes the numbers consumed, with units and source evidence.

[garcia-ochoa-gomez]: https://doi.org/10.1016/j.biotechadv.2008.10.006
[oldshue]: https://doi.org/10.1002/bit.260080103
[nienow]: https://doi.org/10.1007/s10616-006-9005-8
