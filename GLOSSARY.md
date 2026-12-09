# fermPlot glossary

Terms for fermentation data and the work people do with it. Use one term per concept
in code, UI text and documentation. The names after _Avoid_ are synonyms to leave out.

## Workspaces and runs

**Workspace**:
One team's area for runs, experiments, artifacts, boards and their evidence. A person
uses these records through their membership in one workspace at a time.
_Avoid_: tenant, project

**Role**:
The actions a person can take in a workspace. Each role includes the actions above it.

- `viewer`: reads the data of the workspace.
- `technician`: also uploads files, adds data to runs, and makes charts and boards.
- `scientist`: also corrects data, plans and analyzes experiments, and publishes reports.
- `admin`: also archives runs and experiments, and reads the audit trail.

Editing the shared catalog requires a separate [platform admin grant](docs/agents/write-path.md#platform-and-credential-writes).

See [system identity](docs/glossary/workspaces.md#workspace-authority) for internal response work.

**Run**:
One fermentation in one vessel. A run belongs to one workspace. It belongs to one experiment
or to no experiment.
_Avoid_: experiment, batch, trial

**Organism**:
The taxonomic species that a run grew. The shared organism catalog gives its code,
scientific name and NCBI Taxonomy ID. Use that ID to join published data to an organism.

**Strain**:
Free text for a strain or cell line within a run's organism. A run needs an organism
before it can name a strain. Example: Cricetulus griseus with the strain `CHO-K1`.

**Time origin**:
The instant that is 0 h for a run. fermPlot measures elapsed time from it for timestamped
readings. A reading from an elapsed-time column keeps its hour on the source's clock.
A scientist can declare the origin. Without a declaration, fermPlot derives it from the
earliest absolute timestamp in successful time-series ingestion.

A scalar response needs both a declared run origin and a recorded clock alignment to
place a timestamped event on an elapsed-only source. The alignment matches the source's
0 h to the run's 0 h.

**Event**:
Something a person records on a run, such as inoculation or the start of feed. An event
usually has a time, but a person can save it without one.

**Phase**:
A named interval a person records, such as the feed phase. Events and phases mark run
times separately from observations.

**Sample**:
Material that a person took from a run at one time.

## What is measured

**Metric**:
A quantity that a lab measures on a run. Examples: biomass, glucose, dissolved oxygen.
_Avoid_: parameter, variable, signal

**Unit**:
The unit of measurement of a number. Example: in "glucose 4.2 g/L", the unit is g/L.
_Avoid_: scale

**Catalog**:
The shared list of metrics, units, organisms and species. Metrics and units have versions.

**Observation**:
One recorded value of one metric on one run. An observation is a reading or an assay
result.
_Avoid_: measurement, data point, data row

**Reading**:
An observation from a time-series file: the value of one metric at one time. Example:
dissolved oxygen 41 % at 12.5 h. A reading can have no number.

**Assay result**:
An observation that a laboratory reports for one sample. It can hold a number, a limit
such as "less than 0.1 g/L", text or structured data. A scalar response keeps the limit
as evidence and excludes it from numeric calculations. A person uploads an assay sheet
or enters results one at a time.

**Aliquot**:
A portion of a sample prepared for an assay.

**Injection**:
One instrument reading from an aliquot, such as one HPLC injection from a vial.

**Repeat ordinal**:
A positive number that distinguishes a repeat assay reading when recorded.

**Titer**:
Product mass or activity per volume of broth. A [titer basis](docs/contracts/scientific-specifications.md#titer)
identifies how the lab reported the product.

- **Concentration** measures product mass per volume of broth.
- **Cell content** measures product mass per dry cell mass.
- **Mass fraction** measures product mass per broth mass.
- **Active titer** measures product activity per volume of broth.

**Value condition**:
The kind of entry a file gives for a reading. The curated form keeps this condition
through point corrections.

- `finite`: a number.
- `nan`: "not a number".
- `pos_inf`: positive infinity.
- `neg_inf`: negative infinity.
- `blank`: an empty cell.
- `invalid_lexical`: text that fermPlot cannot read as a number.

_Avoid_: quality, status, flag

**Quality**:
A label that plots and calculations use to select eligible observations.

- `good`: default plots and responses include eligible values.
- `suspect`: a check failed or a person doubts the value. Default plots include it.
  A plot's quality filter can omit it. A response must ask for it explicitly.
- `bad`: plots omit it by default. Responses exclude it.

Time-series ingestion assigns `good` or `suspect`. A scientist or admin can change a
reading's quality. An assay sheet sets its results' quality on import. A technician
can enter an assay result with `bad` quality. Curation applies to readings.

## How data enters a run

**Source**:
One uploaded file as it applies to one run. A time-series file gives readings. An assay
sheet gives assay results. Splitting a file across runs creates one source for each run
the uploader selects. A manual assay result has no source file.

**Channel**:
One series of values in a source. Example: the dissolved oxygen column of a bioreactor
export. An assay source has one channel, which holds all its assay results.

**Acquisition**:
The observations of one run that come from one of these:

- one channel of a time-series source, or several channels a person explicitly maps to
  the same acquisition, such as one probe logged in two files;
- one assay source;
- the manual assay results for one metric and method, or an individual historical
  manual entry.

An import assigns each observation to an acquisition of its own kind. Two pH probes in
one vessel give separate acquisitions and plot series. A scalar response selects one
acquisition for each run.

**Technical replicate**:
One of several observations of the same quantity at the same time on one run, such as
three injections from one HPLC vial. fermPlot keeps accepted repeat observations
separately. It refuses duplicate absolute timestamps within one time-series channel.
The response method determines how to use repeated observations. A mean can use several.

**Ingestion**:
Reading a source file and storing its observations. A new source queues ingestion.
A duplicate upload can reuse the source or its active job. To **reprocess** a source
is to ingest it again.

**Generation**:
The observations from one successful ingestion of a source. Reprocessing publishes a new
generation and deletes the old one in the same transaction. A failed reprocess leaves the
current generation in place.
_Avoid_: version, batch, import

**Metric mapping**:
The metric, unit and unit evidence for one channel, or a rule to ignore the channel.
Example: the column "DO [%]" maps to dissolved oxygen in %.

**Unit evidence**:
The facts that show why fermPlot gave a channel its unit. Example: the header
"Glucose [g/L]".

**Layout profile**:
Rules for reading a lab file's format, header, units, number format and columns. The
source keeps its layout as part of its interpretation.

**Source profile**:
A workspace's layout profile and optional channel rules for one type of lab file.
Each change makes a numbered revision. A person approves or rejects a revision once.
Approval applies to the preview the person reviewed. An upload can use an approved
revision, an inline layout or the default parser.
_Avoid_: template, parser config, import preset

**Layout fingerprint**:
A code from the file's header and layout that helps find matching source profiles.
Upload review preselects a sole match. When several match, the uploader can choose one.
The uploader can also make a new profile.

## Stored forms and corrections

**Layer**:
One of three forms of a reading, from the file to the plot. An assay result has no
layers.

- **Raw**: the reading as the file gave it, with its row and column in the file.
- **Normalized**: the reading after fermPlot identified its metric and its unit, where
  that was possible.
- **Curated**: the normalized reading with the curations of a scientist. fermPlot plots
  this form and uses it in calculations.

A reading needs a mapped metric. An unresolved or incompatible mapped unit blocks
curation. A mapping can have no unit, for example after a scientist clears a unit fermPlot
does not recognize. If the metric has no default unit either, fermPlot can still curate
the reading without one. Ingestion
creates this form without a scientist reviewing each reading.

**Curation**:
A recorded action of a scientist on the readings of a run. The actions are:

- mark a reading `suspect` or `bad`, or remove that mark;
- change the number of a reading;
- change the metric of a channel, after which fermPlot reprocesses the source;
- add a deviation note;
- reverse an earlier curation.

Point corrections preserve the raw and normalized forms. A remap creates a new
generation. Reprocessing reapplies eligible corrections for that source and records why
any could not carry over. Deviation notes stay in the action history. A scientist cannot
reverse a reversal.

**Deviation note**:
A note that a scientist adds to readings to record something unusual. It changes no
value. Example: "foam-over at 30 h".

**Data revision**:
A counter on a run. When fermPlot saves a change to the run's scientific inputs, the
counter increases once, even if many observations change. Examples include the following.

- a new generation;
- a curation that changes a number, a quality or a metric;
- a change to an event, a phase, a sample or an assay result;
- a change to the run's time origin, organism or strain;
- aligning a source's clock with the run's or withdrawing that alignment.

Renaming, editing the description, changing status or adding a deviation note leaves the
revision alone. Archiving can change an experiment comparison at the same run revision.
A scientific read takes its rows and revision from one database snapshot. Live run reads
serve the current revision.
_Avoid_: version, updated-at, ETag

**Audit trail**:
The append-only record of data changes. An action can record before and after values.
Large snapshots keep a preview. Workspace admins can read their workspace trail.
Platform admins can also read workspace entries through the platform audit endpoint.
_Avoid_: audit ledger, audit log

**Run status**:
A label for the run's data and archive state.

- `draft`: the starting status. A draft can already hold manual assay results. A
  scientist can restore an archived run to draft.
- `completed`: the run has a stored measurement channel or assay result. Successful
  ingestion can complete a draft. A scientist can also restore an eligible archived run
  as completed, including a run with only manual assays. The fermentation can still
  be in progress.
- `archived`: an admin set the run aside. It keeps its data, experiment and existing binding.
  Experiment calculations leave it out, and it cannot take a new binding.
- `running`: a reserved status. Current writes never move a run into it.

## Species balances

**Species**:
What a balance counts, such as glucose, ethanol or biomass. A metric that reports an
amount can name the species it measures.

**Ingredient**:
What a lab weighs out, such as ammonium sulfate. One mole of ammonium sulfate gives two
moles of ammonium. The main closure ratio counts an unassayed ingredient as used up only
when `used_by_cells` is `yes`. A separate ratio also counts the known contributions of
ingredients with `no` or `not_known` as used up. For example, yeast extract with unknown
use adds its carbon only to the second ratio's input.

**Composition**:
A formula with its charge. Only an empirical formula can include an ash fraction.
A molecular formula uses whole counts and `·`, `*` or `.` between parts, such as the water
of a hydrate.
An empirical formula uses decimal counts per carbon mole. Without a formula, a composition
can give **element fractions**, such as grams of carbon or nitrogen per gram of ingredient.
The **ash fraction** is the share of dry mass the formula does not describe.

**Degree of reduction**:
The moles of electrons one mole gives up on oxidation to CO2, H2O, NH3, phosphate and
sulfate. For those elements it is `4C + H - 2O - 3N + 5P + 6S - charge`. K, Na, Mg, Ca and
Cl contribute by their fixed valence. Element fractions and formulas with other elements
have no degree of reduction here.

**Solution**:
A liquid added to the vessel with a stated composition, such as a medium, feed, base
or inoculum. A declaration belongs to one run.

**Bottle scale**:
A scale that weighs the bottle a pump draws solution from. Its readings give the mass
remaining in the bottle.

**Addition**:
A quantity that enters the vessel at a stated time. A balance takes the mass of each
species in the addition, such as the glucose in a bolus.

**Stated addition**:
An amount of a solution put into the vessel at a stated elapsed hour, for a solution
delivered through additions instead of a channel.

**Calibration**:
A factor a run declares for one optical density metric. It gives grams of dry cell
weight per liter of broth for each unit of the reading.

**Species balance**:
An account of one species over an interval. The terms are the amounts at the start and
end and the amounts delivered, withdrawn in samples or removed by another route.

**Closure**:
For carbon, nitrogen or electrons, the amount formed divided by the amount consumed on
the net-conversion basis. For mass, the calculated end mass divided by the measured end
mass on the inventory basis. The signed unaccounted amount gives the difference between
the corresponding amounts.

**Broth** and **liquid**:
Broth is the liquid and cells in the vessel, excluding gas. Liquid is the cell-free part.
The **liquid fraction** is the liters of liquid per liter of broth, above zero and at most
one. Multiply a liquid-basis concentration by this fraction to get a broth-basis value.

**Working volume** and **gas hold-up**:
Working volume is the broth volume. Its series names its source, such as a probe, mass
over density, a controller, or a reconstruction from additions and withdrawals.
Gas hold-up is the gas share of the aerated volume. Gas raises the measured level.
_Avoid_ for working volume: level, fill volume

## Experiments

**Experiment**:
A set of runs that a scientist plans and compares. An experiment has a design: its factors,
its planned units and their factor values. Older text may say "study".
_Avoid_: campaign, project

**Analysis plan**:
An experiment's analysis declarations and pinned conventions.

**Revised after results were available**:
A revision a scientist saves when the experiment already has a published response result.

**Correction**:
A revision marked by its author with evidence.

**Factor**:
A process input that an experiment changes on purpose. A factor is numeric, such as
temperature or feed rate, or categorical, such as strain.

**Planned unit**:
One fermentation that the design of an experiment plans, with its factor values. At most one
run fills a planned unit at one time. Example: a design with three fermentations at
30 °C and three at 37 °C has six planned units.
_Avoid_: design unit, experimental unit

**Factor value**:
The planned factor value is the value the design specifies for a planned unit. A recorded
factor value belongs to the binding of the run that produced it. If a different run fills
the unit, it keeps the unit's planned value and has its own recorded value once entered.
_Avoid_: condition, level, setpoint

**Replicate**:
One of several planned units with the same planned factor values. A replicate can stay
empty. Each filled replicate has its own run.
_Avoid_: biological replicate

**Replicate kind**:
When authoring a design, a scientist declares how to count a planned unit in factor effects.

- `independent` declares an independent fermentation. The fit counts it once.
- `grouped` declares a shared preparation, such as a seed culture. The scientist names the
  replicate group. Eligible members must share a block and planned factor values. The fit
  averages available responses in the group on the declared raw or log scale and uses that
  mean once.
- `unspecified` leaves the replicate kind undeclared. An eligible unit with this kind
  prevents a fit, as does an eligible `grouped` unit without a group.

Frozen prepared payloads can carry `biological` or `technical`. The reader interprets
them as `independent` and `grouped`, respectively.

**Binding**:
The link between one run and one planned unit. A scientist makes it when the scientist
assigns the run to the planned unit. When a scientist removes the run, fermPlot ends the
binding and keeps it as history.

**Reference run**:
A run that an experiment shows for comparison. The run does not belong to that experiment.

**Experiment status**:
A label on an experiment that tells you where the experiment is in its life. A scientist can change
the design while the experiment is `planned` or `active`.

- `planned`: the experiment has not started.
- `active`: the experiment has started. A scientist starts it. The first run that a scientist
  assigns to a planned unit, or moves into the experiment, also starts it.
- `completed`: a scientist wrote a conclusion and completed the experiment. Nobody can change
  the design until a scientist opens the experiment again. An admin can also give this status
  to a `legacy` experiment.
- `archived`: an admin set the experiment aside. fermPlot does not delete it. An admin can
  restore it.
- `legacy`: a person made the experiment before fermPlot had experiment designs. It stays `legacy`
  until an admin gives it one of the other statuses.

**Completion snapshot**:
A fixed copy of the conclusion, design, runs and available response evidence at experiment
completion. The snapshot keeps incomplete cells when the response matrix is available.
A scientist completing with incomplete evidence acknowledges it and gives one reason
for the completion.

## Analysis choices

See [Analysis choices](docs/glossary/analysis-choices.md).

## Responses

**Response**:
A quantity an experiment compares across runs and the method that calculates it, such as
maximum titer. A change to the method makes a new response version. An experiment with active
responses has exactly one active primary response.

**Response result**:
A response's evaluation outcome for one run.

- `value` carries a number, such as maximum titer of 4.1 g/L for run R-12.
- `missing` means the run has no value that the method can use.
- `incompatible` means the method cannot use the run's values or the window it needs.
- `ambiguous` means the method cannot choose an input, such as an acquisition or an
  occurrence of a repeated event.

A non-value outcome carries a separate `reason` code. For example,
`no_candidate_within_tolerance` explains `missing`, and `event_untimed` explains
`incompatible`. A prepared cell has a separate `freshness` field. A stale cell can
still carry a retained value.

**Response value change**:
An immutable record of the previous and new outcomes and the causes of a changed
result for the same response version and run.

**Response job**:
The background work that calculates one response result.

**Retained inputs**:
The observations, time window, units and method fermPlot keeps for a response result.
They record the run revision and catalog fingerprint so a person can inspect or replay
the calculation. A catalog change can make the result stale even at the same run revision.

## Artifacts and boards

See [Artifacts and boards](docs/glossary/artifacts-and-boards.md).
