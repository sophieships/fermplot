# Run volume

A run declares where its working volume comes from. The declaration is workspace data
owned by the run; the table is `run_volume_sources` (`backend/app/models/run_volumes.py`).
The balance reads the volume in the form the declaration names
(`reactor-balance.md`, "Inputs").

## A declaration

A run has at most one declaration. There is no default: a run that declares none has no
working volume, and every balance over it is `no_volume_channel`.

| `source` | `metric_id` names a metric of kind | Also carries |
| --- | --- | --- |
| `measured` | `volume` | `reading`: `ungassed_volume` or `gassed_level` |
| `weight_over_density` | `vessel_mass`, the broth mass | `broth_mass_tared: true` and a `density` |
| `controller` | `volume` | nothing |
| `reconstructed` | `volume` | nothing |

The metric names the channel on the run that holds the series. A broth mass is read from a
tared channel: the empty vessel and what hangs on it are already taken off. A
`weight_over_density` declaration states this with `broth_mass_tared`; how a tare is
declared for a channel that still includes the vessel belongs to #207.

**Density.** A `weight_over_density` declaration carries its density in g/L, in one of
three forms:

- `series`: `metric_id` names a metric of kind `density` whose channel on the run holds
  the density;
- `value`: one measured `g_per_l`, holding from `start_hours` to `end_hours` of elapsed
  run time, both ends included;
- `constant`: a declared `g_per_l` with its `source`, a text that says where the number
  comes from and is not blank.

There is no default density, and 1.00 g/mL is never filled in.

The table enforces the same shape: a `reading` only on `measured`, the tared statement
and a density form only on `weight_over_density`, the columns of exactly one form, a value
range that does not end before it starts and a constant source that is not blank.

## Commands

Both commands go through `run_scoped_command`, take an `Idempotency-Key`, need the
workspace scientist role, and answer a run command receipt (`kind: run`).

| Route | Effect |
| --- | --- |
| `PUT /api/runs/{run_id}/volume-source` | Declares the source. Declaring what the run already declares changes nothing. A different declaration removes the old row and writes a new one. |
| `DELETE /api/runs/{run_id}/volume-source` | Removes the declaration. A run with none is unchanged. |

A command that changes the declaration moves the run's data revision once and writes one
audit row, target `run_volume_source` with the run's id: `create`, `update` (a changed
declaration) or `delete`, with the declaration before and after.

A refused declaration answers `422 volume_source_invalid` with a `message` and the
`field` it names, and changes nothing:

| `field` | Refused when |
| --- | --- |
| `metric_id` | No metric has the id, or its kind is not the one the source reads |
| `reading` | A `measured` source has none, or another source has one |
| `broth_mass_tared` | A `weight_over_density` source does not state it, or another source does |
| `density` | A `weight_over_density` source has none, or another source has one |
| `density.metric_id` | No metric has the id, or it is not of kind `density` |
| `density.end_hours` | A density value's range ends before it starts |
| `density.source` | A constant density's source is blank |

The balance refuses a density at or below 0, a gassed level and a density that does not
cover a time.

## Read

`GET /api/runs/{run_id}/volume-source` answers `run_id` and `volume_source`: null when the
run declares none, otherwise the source, its metric (id, code and name), `reading`,
`broth_mass_tared`, `density` in the form it was declared, the density metric for a
`series`, and who declared it and when. Any workspace viewer may read it. A run the caller
cannot see answers the generic `404 not_found` on every route.

## The balance input

`working_volume` (`backend/app/services/reactor_inputs.py`) builds `ReactorRecord.volume`
from the declaration and the run's channels by metric id, in litres for a volume, grams
for a broth mass and g/L for a density: `MeasuredVolume`, `WeightOverDensity` (with
`DensitySeries`, `DensityValue` or `DensityConstant`), `ControllerVolume` or
`ReconstructedVolume`. A run with no declaration, or without the channel its declaration
or its density series names, has no volume. The builder refuses nothing else.
