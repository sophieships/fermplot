# Run solutions

A solution is a liquid added to the vessel with a stated composition. It belongs to
one run and its workspace. Deleting a run deletes its solutions, their lines, and
their stated additions.

## A declaration

A solution has a name unique within the run, ignoring case, and an ordered list of
composition lines. It can name a delivery channel by its metric ID and carry lot text
and a density in g/L with its source. The channel records cumulative mass delivered,
cumulative volume delivered, or bottle weight.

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
or changed. A batch medium or inoculum has one addition at the start of the run. An
addition leaves the run's working-volume series unchanged.

## Read

`GET /api/runs/{run_id}/solutions` is available to workspace viewers. It returns
`run_id` and `solutions` in name order. Each result has the stored declaration, the
channel metric's ID, code, and name when present, and who declared it and when. A run
without solutions returns an empty list. A run the caller cannot see returns the
generic `404 not_found`.

Each solution lists `additions` in elapsed-hour order, with ties ordered by declaration
time and then ID. Each addition gives its amount, unit symbol, elapsed hour, ID, and who
declared it and when. A solution with a channel has an empty list.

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

The command checks the declared recipe and the other recipes on the run. On a mass
or bottle-weight channel, per-liter strengths need the solution's density. On a volume
channel, per-gram strengths need it. Recipes on the same run must agree on any stated
`used_by_cells` answers for a species, including species credited by ingredients and
stocks.

| Status and code | Field or context | Reason |
| --- | --- | --- |
| `422 solution_invalid` | `name` | The run already has a solution with this name, ignoring case. |
| `422 solution_invalid` | `channel_metric_id` | The metric is missing or has a disallowed quantity kind. |
| `422 solution_invalid` | `bottle` | A bottle-mass channel requires bottle settings. Other channels and recipes without a channel cannot use them. |
| `422 solution_invalid` | `bottle.resolution_g`, `bottle.change_hours` | Resolution must be positive and change times must strictly increase. |
| `422 solution_invalid` | `density.g_per_l`, `density.source`, `lines[i].density.g_per_l`, `lines[i].density.source` | A stated density must be positive and have a source. |
| `422 solution_invalid` | `density`, `lines[i].density` | Conversion between bases needs a density. |
| `422 solution_invalid` | `lines[i].unit` | The unit is unknown or unsuitable for the line, or a molarity lacks a formula. |
| `422 solution_invalid` | `lines[i].value`, `lines` | A strength is outside its range or mass fractions sum to more than one. |
| `422 solution_invalid` | `lines[i].species` | The species is unknown. |
| `422 solution_invalid` | `lines[i].solution_id` | The stock is missing, the recipe forms a cycle, or a nested recipe cannot build. |
| `422 solution_invalid` | `lines[i].used_by_cells`, `lines[i].solution_id`, `lines` | Recipes disagree on whether the cells use a species. |
| `409 solution_in_use` | `named_by` | Other solutions name this stock. The response lists their names. |

## The balance input

The bottle-scale and delivered-species builders come in PR 4.
