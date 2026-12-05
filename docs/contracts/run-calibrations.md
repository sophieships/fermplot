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
