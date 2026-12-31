# Run quantities

A workspace scientist declares up to 12 active names per run, unique without regard
to case. An archived run remains readable. Delegated credentials cannot access these
operations. All paths below are relative to `/api/runs/{run_id}/quantities`.

- `POST /preview` takes an experiment scalar or balance specification. It runs the bounded
  snapshot reader under interactive admission and returns a value or refusal plus a
  review digest. The digest binds the spec, run and data revision, approved plan,
  catalog epoch, evaluator, resolver and balance convention. The read creates no analysis.
- `POST` takes an idempotency key and an action. A declaration (`declare`) needs
  a name, spec and review digest. An edit (`edit`) also needs the current job ID and
  change reason. A recomputation (`recompute`) needs the current job ID. Removal
  (`remove`) needs the current job ID and change reason. A successful command
  returns a run receipt and records the change in the audit log. Declarations
  consume run data and never advance the data revision themselves.
- `GET` returns the active declarations. The latest job state and failure are
  separate from the last published result. A workspace viewer sees the published
  spec, outcome, units, resolved window, accounting, interval, computation time
  and evidence identifiers. Freshness follows the experiment dependency rules.
  Reads never schedule work.

The first job ID identifies a quantity. Every edit starts a new version. Recompute
keeps the declaration version and requests a fresh snapshot. A superseded or
removed job cannot publish. The response worker shares its workspace slots,
storage reservations, evaluator and publication transaction with experiment jobs.
Published analysis runs, results and input manifests survive removal.

## Calculation evidence

A scalar may carry one versioned `formula`. It embeds a second definition or
a factor with its unit. Both inputs use one snapshot, storage reservation,
combined observation limit and publication. The review covers the copied
definitions. Retained observations identify their side in `input_key`.
The result includes `calculated` with a readable formula, input values, times,
sample IDs, exclusion reasons and the count beyond the displayed evidence limit.
Compare and run exports use that published result.

## Growth review

Run quantities use the same scalar and balance
methods as experiment responses. A growth suggestion supplies a candidate window
on the measured signal. A log-linear rate on concentration excludes dilution and
sampling corrections. For a volume-corrected estimate, use growth on amounts.
Both report doubling time as ln(2) divided by the fitted rate when it is positive.

Opening the editor requests `GET /inputs`. It lists distinct approved acquisitions
and proposes an interval with the [growth search](../scientific-methods.md#scalar-methods)
on the selected qualities. A clock gap that overlaps the proposed window sets
`clock_gap` and withholds the suggestion. A manually selected interval is checked
independently. The result counts skipped values in its window. No fit is reported at this step. The scatter plot keeps
up to 400 points per series. The evaluator always reads the full series.

A reviewed growth declaration pins one acquisition, metric, assay method where
applicable, unit, quality and closed interval. The job retains the original suggested
interval alongside the accepted spec. Equal bounds mean the suggestion was accepted,
different bounds mean it was edited and a null suggestion means manual entry.
Doubling time is ln(2) divided by a positive fitted log-linear rate. Concentration
slopes do not correct for dilution or sampling.

## Titer, comparison and export

Final titer uses the experiment harvest template. It requires one final harvest
event and the last eligible product concentration at or before that event within
the source tolerance. Last observation, minimum, maximum and sample mean are
separate scalar choices.

The live run comparison displays declarations separately for each run. The run and
workspace ZIP archives include the same array under `quantities` in each
`run.json` for human exports. Its `published` field is null until publication
and its `stale_reasons` belong to that published value. Delegated exports omit
these declarations.

A closer censored harvest observation withholds the titer and preserves the
limit and direction. An explicit non-detect also withholds the selected endpoint.
An earlier non-detect permits a measured final value. An empty cell does not
supply a candidate. The reported time identifies the selected observation.

`GET /readings?analysis_id=…&offset=0` reads at most 200 observations per
page from the retained analysis. The first page also holds a reduced plot
over the whole saved input for each role and unit, with separate markers
for detection limits. Later pages change the table only. A legacy censored
record lacking a direction cannot supply a plotted point or a bare value.

## Balances and saved observations

The run editor uses the experiment input roles for growth on amounts, net formation,
yield, volumetric productivity and specific rates. The scientist supplies the maximum
gap between bracketing readings. The shared resolver applies run volume, feed,
opening amounts and withdrawals. A missing input yields the same refusal as it does
in an experiment. The run uses the current analysis convention. A change between
review and publication prevents that job from publishing. A later change to the
convention document marks the published result stale. Its original convention
version stays visible.

For a matching cumulative delivery or sampled-volume series, choose the series
or explicitly use only the run's feed or sample records. Saved channel bindings
survive editing. The preview and saved result distinguish these sources. The
net formation editor accepts a closing bound. Its reported interval starts at
the evidenced opening and ends at the last usable observation up to that bound.

The editor plots both inputs to yield and specific rates against the same
time axis. A drag on either plot changes the shared window. Productivity
results name the measured matrix. Supernatant, production phase and whole
cycle declarations can be recomputed but the run editor cannot change them.
