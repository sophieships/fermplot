# Run solutions

A solution is a liquid added to the vessel with a stated composition. It belongs to
one run and its workspace. Deleting a run deletes its solutions, their lines, and
their stated additions.

## A declaration

A solution has a name unique within the run, ignoring case, and an ordered list of
composition lines. It can name a delivery channel by its metric ID and carry lot text
and a density in g/L with its source. The channel records cumulative mass delivered,
cumulative volume delivered, bottle weight, or a feed rate.

A rate channel requires `rate_basis`. The whole-vessel metrics `feed_volume_rate`
(`mL/h`) and `feed_mass_rate` (`g/h`) take `vessel`. The per-litre metrics
`feed_volume_rate_per_liter` (`mL/(h·L)`) and `feed_mass_rate_per_liter` (`g/L/h`
or `g/(h·L)`)
take `current_volume` or `initial_volume`. Cumulative, bottle-weight, and stated
deliveries omit the rate basis.

A line states its value and the catalog unit symbol. A species line names a species or
ingredient and states a mass fraction, mass per volume, molarity, or volume fraction.
A molarity needs the named row's formula. A species line with a volume fraction
needs the diluted ingredient's density and source. An ingredient gives the species
listed in the catalog, and a line can override whether the cells use it up.

A stock line names another solution from the same run and states its dose as a
volume fraction. The stock's own density is needed to convert its mass fractions to
that basis. A stock may have no lines when its recipe is unknown. A flattened recipe
names the solutions it used without a recipe. A recipe that names itself through
another solution cannot build. The database refuses deletion of a stock while
another solution names it.

Bottle scale metadata states the resolution in grams and the times of bottle changes in
elapsed hours as declared. The times do not move when the run's origin changes.
The database stores null for no change times. Density, scale resolution, strength, value,
and unit have no defaults.

## Stated additions

A solution is delivered through a channel or through stated additions. Each stated
addition records a positive amount in a mass or volume unit and a finite elapsed hour.
The hour may be negative and keeps its stated value when the run's origin is declared
or changed. The kind is `initial_charge` for batch medium, inoculum and other opening
charges, or `addition` for a delivery during the run. When a command omits the kind,
hours at or below zero default to `initial_charge` and later hours to `addition`.
A stated delivery leaves the run's working-volume series unchanged.

## Read

`GET /api/runs/{run_id}/solutions` is available to workspace viewers. It returns
`run_id` and `solutions` in name order. Each result has the stored declaration, the
channel metric's ID, code, and name when present, and who declared it and when. A run
without solutions returns an empty list. A run the caller cannot see returns the
generic `404 not_found`.

Each solution lists `additions` in elapsed-hour order, with ties ordered by declaration
time and then ID. Each addition gives its kind, amount, unit symbol, elapsed hour, ID,
and who declared it and when. A solution with a channel has an empty list.

`holds` gives the calculated strengths in grams of species per gram or liter of
solution, and the names of recipes with no lines. When a recipe cannot build against
the current catalog, its declaration still appears with `holds: null` and a
`not_built` code and message.

## Commands

Workspace scientists can declare a solution with `POST /api/runs/{run_id}/solutions`
and replace or remove it with `PUT` or `DELETE` at
`/api/runs/{run_id}/solutions/{solution_id}`. Each command requires `Idempotency-Key`.
Declare returns `201`, and replace and remove return `200`. The receipt gives kind
`run_solution`, the solution ID, and the run's resulting data revision. A run or
solution outside the active scope returns `404 not_found`.

Replacing a declaration keeps its ID so existing stock references still point to it.
Each change writes one audit row with the recipe evidence and moves the run's data
revision once. Replacing a declaration with the same evidence writes only a receipt.
Matching retries replay the first receipt.

Add a stated addition with `POST /api/runs/{run_id}/solutions/{solution_id}/additions`
and remove it with `DELETE /api/runs/{run_id}/solutions/{solution_id}/additions/{addition_id}`.
Both require a workspace scientist and `Idempotency-Key`. Add returns `201` and
remove returns `200`. The receipt gives kind `run_solution_addition`, the addition ID,
and the run's resulting data revision. A run, solution, or addition outside the active
scope returns `404 not_found`.

Each add or remove writes one audit row and moves the run's data revision once.
To correct an addition, remove it and add a new one. Removing a solution also
deletes its additions and lists them in the solution's DELETE audit evidence.

The command checks the declared recipe and the other recipes on the run. On a mass
or bottle-weight channel, per-liter strengths need the solution's density. On a volume
channel, per-gram strengths need it. An addition uses the same density rule for its
mass or volume basis. Recipes on the same run must agree on any stated
`used_by_cells` answers for a species, including species credited by ingredients and
stocks.

| Status and code | Field or context | Reason |
| --- | --- | --- |
| `422 solution_invalid` | `name` | The run already has a solution with this name, ignoring case. |
| `422 solution_invalid` | `channel_metric_id` | The metric is missing or has a disallowed quantity kind. |
| `422 solution_invalid` | `channel_metric_id` | The rate channel's unit must convert to the unit of its quantity kind. |
| `422 solution_invalid` | `rate_basis` | The basis is missing for a rate channel, incompatible with its quantity kind, or supplied without a rate channel. The message names the solution. |
| `422 solution_invalid` | `bottle` | A bottle-mass channel requires bottle settings. Other channels and recipes without a channel cannot use them. |
| `422 solution_invalid` | `bottle.resolution_g`, `bottle.change_hours` | Resolution must be positive and change times must strictly increase. |
| `422 solution_invalid` | `density.g_per_l`, `density.source`, `lines[i].density.g_per_l`, `lines[i].density.source` | A stated density must be positive and have a source. |
| `422 solution_invalid` | `density`, `lines[i].density` | Conversion between bases needs a density. |
| `422 solution_invalid` | `lines[i].unit` | The unit is unknown or unsuitable for the line, or a molarity lacks a formula. |
| `422 solution_invalid` | `lines[i].value`, `lines` | A strength is outside its range or mass fractions sum to more than one. |
| `422 solution_invalid` | `lines[i].species` | The species is unknown. |
| `422 solution_invalid` | `lines[i].solution_id` | The stock is missing, the recipe forms a cycle, or a nested recipe cannot build. |
| `422 solution_invalid` | `lines[i].used_by_cells`, `lines[i].solution_id`, `lines` | Recipes disagree on whether the cells use a species. |
| `422 solution_invalid` (PUT) | `channel_metric_id` | The solution has stated additions. |
| `422 solution_invalid` (PUT) | `density` | A stored addition of this or another solution needs a density after the proposed replacement. |
| `409 solution_in_use` | `named_by` | Other solutions name this stock. The response lists their names. |
| `422 addition_invalid` | `amount` | The amount is at or below 0. |
| `422 addition_invalid` | `unit` | The unit must be a known mass or volume unit, and converting to its basis must have the required density. |
| `409 solution_has_channel` | | The solution names a delivery channel. |

## The balance input

`read_run_facts` reads the declared solutions with flattened strengths and converts stated
additions to per-species amounts. `apply_run_facts` uses `services/balance/run_facts/terms.py`
to compute cumulative grams from the admitted channels. The reader supplies bottle weights
and cumulative weighed amounts in grams, and cumulative pumped amounts in liters.

A rate channel uses its metric's canonical unit. The run reader converts it to a
rate in grams or liters per hour, with the litre denominator retained for a
per-litre rate. It scales and integrates the readings as described in
[reactor balance](reactor-balance.md#rate-deliveries). An `initial_volume` rate needs
one timed inoculation on the run clock. Otherwise the balance refuses
`inoculation_event_missing` and names the solution and inoculation event count.

A bottle scale counts mass lost since its first reading. At the first reading at
or after a stated change, the delivered amount holds and that reading becomes the
new bottle's tare. Within one bottle, a reading above its lowest earlier reading
is a reversal. A reversal below the stated resolution holds the delivered amount.
A reversal at or above the resolution gives `bottle_reversal` with the
`solutions.<name>` input, elapsed time in hours, and size in grams. A jump alone never starts a new bottle.

Delivered species mass is the delivered amount times the species strength on the
delivery's basis. For weighed delivery, divide per-liter strength by the solution's
density in g/L and add it to per-gram strength. For pumped delivery, multiply
per-gram strength by that density and add it to per-liter strength. A conversion
between bases that needs missing density gives `solution_density_missing` and
names the solution.

Deliveries that carry one species add over the span all of them cover, using
linear interpolation at the merged reading times in that span. A species with
disjoint deliveries gives `solution_deliveries_disjoint`. The evaluator reads the species
named by the spec’s metrics. The result lists delivered species outside those roles in
`ignored_delivered_species`. A run solution and an explicit delivered role for its species
give `delivered_twice` with the names of both inputs.
Each channel must bracket the interval and its delivered counter must be nondecreasing.
A reading refusal names the `solutions.<name>` input that caused it.

A stored recipe that fails to build retains its failure code. A balance that reads a
species named by that recipe reports the code and the `solutions.<name>` input. For a
balance that reads none of those species, the recipe contributes only to
`ignored_delivered_species`.

Stated deliveries give the balance elapsed-hour and gram pairs for each species.
The builder converts each amount to grams or liters, applies the strength on that
basis, and puts the pairs in time order by kind. The balance sums additions with any solution
channel deliveries of the same species. It counts additions in
`[t0, t1)` by default and in `(t0, t1]` when the volume source declares
`reading_after_sample`. Initial charges always belong to the opening state and are
excluded from delivered mass. For an unassayed species the unassayed share includes
its opening amount and the additions counted within the interval. Recorded charges and
deliveries establish whether a substrate was [first supplied after inoculation](reactor-balance.md#opening-amount-for-run-formation).


### Mass closure

Mass closure counts the total solution mass using Doran,
[*Bioprocess Engineering Principles*, 2nd ed., section 6.1](https://www.educate.elsevier.com/book/details/9780122208515).
It reads the delivery channel in grams for weighed solutions and multiplies liters
by the solution's declared density for pumped solutions. Stated additions in
`[t0, t1)` use the same conversion. A volumetric amount without solution density
gives `solution_density_missing`. Initial charges are part of the measured start mass.
