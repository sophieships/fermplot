# Run quantities

A workspace scientist declares up to 12 active names per run, unique without regard
to case. An archived run remains readable. Delegated credentials cannot access these
operations. All paths below are relative to `/api/runs/{run_id}/quantities`.

- `POST /preview` takes the experiment scalar specification. It runs the bounded
  snapshot reader under interactive admission and returns a value or refusal plus a
  review digest. The digest binds the spec, run and data revision, approved plan,
  catalog epoch, evaluator and resolver. The read creates no analysis.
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

## Growth review

Opening the editor requests `GET /inputs`. It lists distinct approved acquisitions
and proposes an interval with the [growth search](../scientific-methods.md#scalar-methods)
on the selected qualities. No fit is reported at this step. The scatter plot keeps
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
limit and direction. A missing numeric result may leave an earlier eligible
observation within tolerance. The reported time identifies it.

`GET /readings?analysis_id=…&offset=0` reads at most 200 observations per
page from the retained analysis. The first page also holds a reduced plot
over the whole saved input for each role and unit, with separate markers
for detection limits. Later pages change the table only. A legacy censored
record lacking a direction cannot supply a plotted point or a bare value.
