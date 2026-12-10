# fermPlot glossary

Standard domain and system vocabulary for fermPlot. Use one term per concept across code, UI text, and documentation. Avoid the synonyms listed after _Avoid_.

## Workspaces and identity

**Workspace**:
An isolated team area within one deployment. A workspace owns runs, experiments, files, observations, artifacts, boards, reports, and receipts. Users access workspace records through an active workspace membership selected via `X-Workspace-ID`.
_Avoid_: tenant, project

**Role**:
The permission level assigned to a workspace membership. Each role includes the permissions of the roles above it.

- `viewer`: reads workspace data.
- `technician`: uploads files, imports observations, edits run records, and authors artifacts and boards.
- `scientist`: curates observations, plans and analyzes experiments, and publishes reports.
- `admin`: archives runs and experiments, revokes workspace credentials, and reads the workspace audit trail.

Modifying the global catalog or deployment settings requires a separate platform admin role.

**System identity**:
The internal service principal used by fermPlot to refresh stale response results within the owning workspace. It has no API key and no workspace membership.

**Catalog**:
The deployment-wide reference list of metrics, units, organisms, and chemical species. Metrics and units are versioned.

## Runs and sampling

**Run**:
A single fermentation or culture executed in one bioreactor vessel. A run belongs to one workspace and to zero or one home experiment.
_Avoid_: experiment, batch, trial

**Organism**:
The taxonomic species cultured in a run, keyed by its NCBI Taxonomy ID in the global organism catalog. Published reference data joins to an organism by NCBI Taxonomy ID rather than by name.

**Strain**:
Free text naming a strain or cell line within a run's organism (for example, `CHO-K1` under *Cricetulus griseus*). A run requires an organism before a strain can be recorded.

**Operation mode**:
The declared bioreactor operating regime of a run, such as `batch`, `fed_batch`, `continuous`, or `perfusion`.

**Time origin**:
The reference timestamp representing 0 h for a run. Elapsed time for timestamped readings is measured from this origin. A scientist can declare the origin explicitly; otherwise fermPlot derives it from the earliest absolute timestamp among successful time-series ingestions.

To place an absolute timestamped event onto an elapsed-time-only source, a scalar response requires both a declared run origin and a recorded **clock alignment** matching the source's 0 h to the run's 0 h.

**Event**:
A recorded operational milestone on a run, such as inoculation, induction, feed start, or harvest. An event carries an **event kind** (a stable catalog code, or `unassigned`), a **source label** (the original text supplied by the user or file), and an optional timestamp or elapsed hour.

**Phase**:
A named time interval recorded on a run, such as an exponential growth phase or feed phase.

**Trigger**:
The elapsed time or measured criterion that initiates a transfer, feed, or induction event.

**Sample**:
A discrete aliquot of culture broth withdrawn from a vessel at a recorded time for offline analysis.

**Aliquot**:
A prepared subsample taken from a physical sample for an analytical assay.

**Injection**:
A single instrument measurement performed on an aliquot, such as one HPLC injection from a sample vial.

**Repeat ordinal**:
A positive integer distinguishing repeated assay measurements of the same aliquot or sample.

**Run status**:
The operational and archival state of a run record, independent of the biological state of the fermentation:

- `draft`: initial state before a measurement channel or assay result is stored, or after restoration without data.
- `completed`: the run holds at least one stored measurement channel or assay result.
- `archived`: set aside by a workspace admin. Observations and existing bindings remain intact, but experiment calculations exclude the run and new bindings are refused.
- `running`: reserved status not assigned by current writes.

## Observations and quality

**Metric**:
A measured or derived physical quantity tracked on a run, such as dissolved oxygen, biomass concentration, or glucose concentration.
_Avoid_: parameter, variable, signal

**Unit**:
The unit of measurement associated with a numeric value, such as `g/L` or `mmol/(L·h)`.
_Avoid_: scale

**Observation**:
One recorded value of a metric on a run, either a time-series **reading** or an offline **assay result**.
_Avoid_: measurement, data row

**Reading**:
An observation imported from a time-series file, recording a metric value at a specific time (for example, dissolved oxygen 41 % at 12.5 h). A reading can have a non-numeric value condition.

**Assay result**:
An offline analytical observation reported for a sample. An assay result can store a finite number, a censored limit (such as `< 0.1 g/L`), text, or structured data. Scalar responses retain censored results as evidence and exclude them from numeric averages and slopes.

**Titer**:
Product concentration or activity in a culture. A [titer basis](docs/contracts/scientific-specifications.md#titer-and-harvest-titer) specifies how the assay reports product:

- **Concentration**: product mass per volume of broth (g/L).
- **Cell content**: product mass per dry cell mass (g/g DCW).
- **Mass fraction**: product mass per broth mass (wt%).
- **Active titer**: product activity per volume of broth (for example, U/mL).

**Value condition**:
The lexical and numeric classification of an ingested reading, preserved through point corrections:

- `finite`: a finite numeric value.
- `nan`: not a number.
- `pos_inf`: positive infinity.
- `neg_inf`: negative infinity.
- `blank`: an empty cell.
- `invalid_lexical`: text that cannot be parsed as a number.

_Avoid_: quality, status, flag

**Quality**:
The eligibility label governing whether plots and calculations include an observation:

- `good`: included by default in plots and responses.
- `suspect`: flagged by validation checks or a scientist. Included in default plots unless filtered out; excluded from responses unless explicitly selected.
- `bad`: excluded from default plots and all responses.

## Data ingestion and storage

**Source**:
One uploaded file scoped to one run. A time-series file produces readings; an assay sheet produces assay results. Splitting a multi-run file creates one source per selected run. Manually entered assay results have no source file.

**Channel**:
One time-ordered series of values within a source, such as a single probe column in a bioreactor export. An assay source has one channel holding its assay results.

**Acquisition**:
A single logical stream of observations on a run originating from one of:

- one time-series channel, or multiple channels explicitly mapped to the same acquisition (such as one probe split across two export files);
- one assay source;
- manual assay results sharing a metric and method, or an individual legacy manual entry.

Two physical probes measuring the same metric in one vessel form separate acquisitions and separate plotted series. A scalar response selects one acquisition per run.

**Technical replicate**:
Repeated measurements of the same quantity on the same run at the same time (for example, triplicate HPLC injections from one vial). fermPlot stores repeated assay observations separately and refuses duplicate absolute timestamps within one time-series channel.

**Ingestion**:
The asynchronous process of parsing a source file, resolving metrics and units, and writing observations. **Reprocessing** ingests an existing source again.

**Generation**:
The complete set of observations produced by one successful ingestion of a source. Reprocessing atomically commits a new generation and deletes the previous generation in the same transaction; a failed reprocess leaves the existing generation intact.
_Avoid_: version, batch, import

**Metric mapping**:
The assignment of a source channel to a catalog metric, unit, and unit evidence, or a rule ignoring the channel.

**Unit evidence**:
The recorded basis for a channel's assigned unit, such as a column header (`Glucose [g/L]`) or an approved catalog plan.

**Layout profile**:
A declarative parsing specification for tabular files, defining file format, header rows, column roles, unit locations, and number formatting.

**Source profile**:
A versioned workspace record pairing a layout profile with optional channel mapping rules for a recurring instrument export format. Revisions are proposed and approved or rejected once against a reviewed preview.
_Avoid_: template, parser config, import preset

**Layout fingerprint**:
A deterministic hash derived from a file's header and layout structure, used to match incoming uploads to approved source profiles.

**Layer**:
One of three stored representations of a time-series reading (assay results do not use layers):

- **Raw**: verbatim value text and source coordinates as parsed from the file.
- **Normalized**: value converted to the mapped metric's canonical unit, when unit resolution succeeds.
- **Curated**: normalized value combined with active scientist curations. Plots, exports, and calculations read this layer.

**Curation**:
An auditable scientist action modifying how observations are interpreted without overwriting raw or normalized layers:

- changing a reading's quality (`good`, `suspect`, `bad`);
- overriding a reading's numeric value;
- remapping a channel to a different metric (triggering source reprocess);
- attaching a **deviation note** (an annotation that changes no value, such as *"foam-over at 30 h"*);
- reversing a prior curation action (reversals themselves cannot be reversed).

**Data revision**:
A monotonic per-run integer counter incremented once per committed command that changes a run's scientific inputs (ingestion, value/quality/metric curation, events, phases, samples, assays, time origin, clock alignment, organism/strain, volume, gas, solutions, or calibrations). Metadata edits such as renaming, status changes, and deviation notes do not increment the data revision.
_Avoid_: version, updated-at, ETag

**Audit trail**:
The append-only database record of state-changing commands, carrying actor attribution and before/after snapshots. The application database role has insert and read privileges only.
_Avoid_: audit ledger, audit log

## Material balances and stoichiometry

**Species**:
A chemical or biological component tracked in a material balance, such as glucose, ethanol, oxygen, carbon dioxide, or biomass.

**Ingredient**:
A weighed medium or feed reagent (such as ammonium sulfate or yeast extract) that supplies one or more chemical species. In elemental closures, an unassayed ingredient counts as consumed in the primary ratio only when `used_by_cells` is `yes`.

**Composition**:
The elemental specification of a species or ingredient, stated in one of three forms:

- a molecular formula with integer atom counts and optional hydrate notation (`·`, `*`, or `.`);
- an empirical formula with decimal atom counts per carbon mole and an optional **ash fraction**;
- explicit **element fractions**, such as grams of carbon or nitrogen per gram of ingredient.

**Degree of reduction**:
The number of available electron equivalents per mole of a compound upon complete oxidation to CO₂, H₂O, NH₃, phosphate, and sulfate: `γ = 4C + H − 2O − 3N + 5P + 6S − charge`, with fixed-valence contributions for K, Na, Mg, Ca, and Cl.

**Solution**:
A liquid stream added to a vessel with a declared composition, such as batch medium, nutrient feed, base, or inoculum. Solutions are delivered either through a time-series channel (mass, volume, rate, or **bottle scale**) or through discrete **stated additions** at specified elapsed hours.

**Bottle scale**:
A gravimetric scale weighing a feed reservoir bottle. Cumulative mass delivered is computed from mass loss across readings, with explicit tare resets at declared bottle-change times.

**Calibration**:
A run-scoped conversion factor for an optical density metric, stated in grams of dry cell weight per liter of broth per canonical optical density unit (`g_per_l_per_unit`).

**Species balance**:
An unsteady-state material account of one species over an interval, combining inventory change, delivered mass, sample and harvest withdrawals, and non-sample removals.

**Closure**:
For carbon, nitrogen, or electrons, the net-conversion ratio of total element formed to total element consumed (`formed / consumed`). For total broth mass, the inventory ratio of calculated end mass to measured end mass. Both report the signed unaccounted amount alongside the ratio.

**Broth**, **liquid**, and **liquid fraction**:
**Broth** is the gas-free mixture of liquid and suspended cells in the vessel. **Liquid** is the cell-free supernatant. **Liquid fraction** (`φ`, in `(0, 1]`) is the volume of liquid per volume of broth; multiplying a liquid-basis concentration by `φ` yields the broth-basis concentration.

**Working volume** and **gas hold-up**:
**Working volume** is the ungassed broth volume in the vessel, declared with its source (measured ungassed volume, tared mass over density, controller volume, or reconstructed volume). **Gas hold-up** is the gas volume fraction in aerated broth, which raises a level probe above the ungassed broth volume.
_Avoid_ for working volume: level, fill volume

## Experiments, analysis, and evidence

**Experiment**:
A planned collection of runs designed to evaluate factor effects on one or more responses. Older code and payloads occasionally use the term "study".
_Avoid_: campaign, project

**Factor**:
An input variable intentionally varied across an experiment, declared as either numeric (such as temperature or feed rate) or categorical (such as strain).

**Planned unit**:
One experimental run slot defined in an experiment design, carrying planned factor values and a replicate declaration. At most one run is bound to a planned unit at a time.
_Avoid_: design unit, experimental unit

**Factor value**:
A factor setting for a planned unit. The **planned factor value** is specified by the design; the **recorded factor value** belongs to the bound run and never silently inherits the planned value.
_Avoid_: condition, level, setpoint

**Treatment**:
Runs bound to planned units in one experiment that share identical complete planned factor values. Blocks and replicate groups pool into the same treatment.

**Replicate** and **replicate kind**:
Multiple planned units sharing the same planned factor values. Each planned unit declares a **replicate kind** governing how Effects models count it:

- `independent`: an independent biological replicate; counted as one experimental unit.
- `grouped`: runs sharing a common preparation (such as one seed train), identified by a replicate group name; averaged on the analysis scale into one experimental unit.
- `unspecified`: undeclared replicate structure; blocks inferential model fitting until declared.

**Binding**:
The link assigning a run to a planned unit. Unbinding closes the binding and retains it in history.

**Reference run**:
An external run included in an experiment view for visual comparison without changing its home experiment or entering inferential fits.

**Experiment status**:
The lifecycle state of an experiment:

- `planned`: design editable, experiment not started.
- `active`: started explicitly or by binding or moving the first run; design remains editable.
- `completed`: design frozen with a **completion snapshot** until reopened.
- `archived`: set aside by an admin without deletion.

**Analysis plan**:
An immutable, versioned record of an experiment's analysis declarations (model terms, factor codings, split-plot strata, equivalence targets, response limits) pinned to one organization convention version. A revision saved after published response results exist is marked **revised after results were available**; an author can also mark a revision as a **correction** with supporting evidence.

**Analysis choice**:
Any setting or fixed rule that affects a computed number or statistical claim, classified in the code register as a **guarantee** (fixed invariant), **default** (rule-selected value or method), or **declaration** (user- or source-supplied fact).

**Response**:
A versioned scalar or balance calculation evaluated across the runs of an experiment (for example, harvest titer or biomass yield). Every experiment with active responses has one primary response.

**Response result**:
The evaluation outcome of one response on one run: `value` (numeric scalar), `bounded` (interval bounds from left-censored substrate assays), `missing`, `incompatible`, or `ambiguous`. Non-value outcomes carry a closed `reason` code. Each published result stores **retained inputs** (observations, window, units, run revision, catalog fingerprint, and method version) for inspection and deterministic replay.

**Artifact**, **artifact version**, and **saved output**:
An **artifact** is a workspace-owned saved chart, response table, KPI summary, Effects outcome, or Markdown narrative. Each edit creates an immutable **artifact version**. A **saved output** (API name: `materialization`) is the frozen rendered payload of one version against specific run revisions and catalog fingerprints.

**Board**:
An editable, ordered layout of artifacts with captions and optional page breaks. Each board item either follows its artifact's current saved output or pins a specific saved output.

**Report edition**:
An immutable snapshot published by a human scientist from a board, freezing its saved outputs, order, captions, layouts, and narrative citations. Report editions are never edited or deleted; corrections publish a new edition.
_Avoid_: snapshot
