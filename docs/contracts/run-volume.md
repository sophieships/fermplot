# Run volume

A run declares where its working volume comes from. The declaration is workspace data
owned by the run; the table is `run_volume_sources` (`backend/app/models/run_volumes.py`).
The balance reads the volume in the form the declaration names
(`reactor-balance.md`, "Inputs").

## A declaration

A run has at most one declaration. There is no default: a run that declares none has no
working volume. A species balance or element closure over it returns `no_volume_channel`.
A [mass closure](reactor-closure.md#mass) uses the independent mass basis in its spec.

| `source` | `metric_id` names a metric of kind | Also carries |
| --- | --- | --- |
| `measured` | `volume` | `reading`: `ungassed_volume` or `gassed_level`, optional `density` and `evaporation` |
| `weight_over_density` | `vessel_mass`, the broth mass | `broth_mass_tared: true`, `density` and optional `evaporation` |
| `controller` | `volume` | nothing |
| `reconstructed` | `volume` | `gas_and_evaporation`, optional `density` and `evaporation` |

The metric names the channel on the run that holds the series. A broth mass is read from a
tared channel: the empty vessel and what hangs on it are already taken off. A
`weight_over_density` declaration states this with `broth_mass_tared`; how a tare is
declared for a channel that still includes the vessel belongs to #207.

The synthetic corpus loader declares `measured` with `reading: ungassed_volume` on
each imported run's `vessel_volume` channel. The simulator samples its liquid volume
trajectory into the measurement CSV's `Vessel Volume (L)` column.

**Density.** Weight over density requires a density. Measured and reconstructed volume
can declare one. Density is in g/L. Values and constants must be positive.

- `series`: `metric_id` names a metric of kind `density` whose channel on the run holds
  the density;
- `value`: one measured `g_per_l`, holding from `start_hours` to `end_hours` of elapsed
  run time, both ends included;
- `constant`: a declared `g_per_l` with its `source`, a text that says where the number
  comes from and is not blank.

The correction for reconstructed volume tries the declared density first, then the
run's `broth_density` channel if the declaration gives no usable reading. There is no
default density.

**Gas and evaporation.** A reconstructed source declares `gas_and_evaporation` as
`counted` if the supplied volume already includes both terms or `not_counted` if
they still need to be applied. Measured, weight over density and reconstructed volume
can declare `evaporation` in one of two forms:

- `series`: `metric_id` names a metric of kind `cumulative_amount_removed` whose
  run channel holds cumulative nonnegative evaporated mass in grams;
- `constant`: a nonnegative `g_per_h` and a nonblank `source` for the rate.

The table enforces each source's allowed fields and the shape of each density and
evaporation form.

## Commands

Both commands go through `run_scoped_command`, take an `Idempotency-Key`, need the
workspace scientist role, and answer a run command receipt (`kind: run`).

The volume dialog sends `If-Match: "run:<run_id>:<data_revision>"` with either command,
using the revision from its declaration read. When supplied, the server checks it
under the run lock and refuses a stale revision with `412 precondition_failed`.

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
| `density` | A `weight_over_density` source has none, or a `controller` source has one |
| `density.metric_id` | No metric has the id, or it is not of kind `density` |
| `density.g_per_l` | A density value or constant is at or below zero |
| `density.end_hours` | A density value's range ends before it starts |
| `density.source` | A constant density's source is blank |
| `gas_and_evaporation` | A reconstructed source has none, or another source has one |
| `evaporation` | A `controller` source has one |
| `evaporation.metric_id` | No metric has the id, or it is not of kind `cumulative_amount_removed` |

Weight over density refuses a density at or below zero or one outside its covered
times. The balance refuses a gassed level.

## Read

`GET /api/runs/{run_id}/volume-source` answers `run_id`, `data_revision` and `volume_source`.
The declaration is null when the run has none. Otherwise it includes the source, its
metric (id, code and name), `reading`,
`broth_mass_tared`, `density`, `gas_and_evaporation`, `evaporation`, metric references
for any declared density and evaporation series, and who declared it and when.
Any workspace viewer may read it. A run the caller
cannot see answers the generic `404 not_found` on every route.

## The balance input

`working_volume` (`backend/app/services/balance/run_facts/volume.py`) builds `ReactorRecord.volume`
from the declaration and the run's channels by metric id, in litres for a volume, grams
for a broth mass and g/L for a density: `MeasuredVolume`, `WeightOverDensity` (with
`DensitySeries`, `DensityValue` or `DensityConstant`), `ControllerVolume` or
`ReconstructedVolume`. A run with no declaration or no channel for its volume or
broth mass has no volume. A declared density series is a working volume input for
weight over density and reconstructed volume. Weight over density needs that channel
when the density is a series.

`read_run_facts` reads the declaration and the volume readings’ pinned profile sample
order. `apply_run_facts` binds the declaration to the admitted channels. With no agreed
sample order, coincident readings use `reading_before_sample` and the record reports
that assumption. For example, 2,060 and 2,163 g at a declared 1,030 g/L give 2.000 and
2.100 L. Product at 1 and 4 g/L on those readings gives 6.400 g of net formation when
withdrawals are unavailable.
