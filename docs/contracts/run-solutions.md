# Run solutions

A solution is a liquid added to the vessel with a stated composition. It belongs to
one run and its workspace. Deleting a run deletes its solutions and their lines.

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

## Read

`GET /api/runs/{run_id}/solutions` is available to workspace viewers. It returns
`run_id` and `solutions` in name order. Each result has the stored declaration, the
channel metric's ID, code, and name when present, and who declared it and when. A run
without solutions returns an empty list. A run the caller cannot see returns the
generic `404 not_found`.

`holds` gives the calculated strengths in grams of species per gram or liter of
solution, and the names of recipes with no lines. When a recipe cannot build against
the current catalog, its declaration still appears with `holds: null` and a
`not_built` code and message.

## Commands

Declaration, replacement, and removal commands come in PR 3.

## The balance input

The run retains its raw channel readings. `reactor_inputs.py` computes cumulative
delivered grams when the balance needs them. The reader supplies bottle weights
and cumulative weighed amounts in grams, and cumulative pumped amounts in liters.

A bottle scale counts mass lost since its first reading. At the first reading at
or after a stated change, the delivered amount holds and that reading becomes the
new bottle's tare. Within one bottle, a reading above its lowest earlier reading
is a reversal. A reversal below the stated resolution holds the delivered amount.
A reversal at or above the resolution raises `bottle_reversal` with the solution,
elapsed time in hours, and size in grams. A jump alone never starts a new bottle.

Delivered species mass is the delivered amount times the species strength on the
delivery's basis. For weighed delivery, divide per-liter strength by the solution's
density in g/L and add it to per-gram strength. For pumped delivery, multiply
per-gram strength by that density and add it to per-liter strength. A conversion
between bases that needs missing density raises `solution_density_missing` and
names the solution.

Deliveries that carry one species add over the span all of them cover, using
linear interpolation at the merged reading times in that span. A species with
disjoint deliveries raises `solution_deliveries_disjoint`. A delivered species
with no assay is unassayed in the balance. The run reader uses these builders
in #64 slice 2.
