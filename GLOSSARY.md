# fermPlot glossary

The words fermPlot uses for fermentation data and for the work that people do on it. Each
concept has one term. The words after _Avoid_ are other names for that concept: do not
use them for it in code, UI text or documentation.

The entries are in the sequence in which a scientist meets them.

## Workspaces and runs

**Workspace**:
The shared area of one team in fermPlot. It holds the runs, the studies, the charts and
the boards of the team. Only the members of the workspace can see them. A person works in
one workspace at a time. Example: the "Upstream" workspace of a process development
group.
_Avoid_: tenant, project

**Role**:
The set of actions that a person can do in one workspace. Each role includes the actions
of the role before it.

- `viewer`: reads the data of the workspace.
- `technician`: also uploads files, adds data to runs, and makes charts and boards.
- `scientist`: also corrects data, plans and analyzes studies, and publishes reports.
- `admin`: also archives runs and studies, and reads the audit trail.

**Run**:
One fermentation in one vessel. A run belongs to one workspace. It belongs to one study
or to no study.
_Avoid_: experiment, batch, trial

**Organism**:
The taxonomic species that a run grew. The shared organism catalog gives its code,
scientific name and NCBI Taxonomy ID. Use that ID to join published data to an organism.

**Strain**:
Free text for a strain or cell line within a run's organism. A run needs an organism
before it can name a strain. Example: Cricetulus griseus with the strain `CHO-K1`.

**Time origin**:
The moment that is 0 h for a run. fermPlot counts the elapsed time of all the data of the
run from it. Example: inoculation at 09:40 is 0 h, so a reading at 21:40 is at 12 h. A
person declares the time origin, or fermPlot uses the earliest time in the data of the
run. A run whose files give only elapsed time has no time origin until a person declares
one.

**Event**:
Something that occurred on a run at one time, which a person records. Examples:
inoculation, induction, start of feed.

**Phase**:
A named interval of a run, which a person records. Examples: batch phase, feed phase,
production phase.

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
The list of metrics and units. All workspaces use the same catalog.

**Observation**:
One recorded value of one metric on one run. An observation is a reading or an assay
result.
_Avoid_: measurement, data point, data row

**Reading**:
An observation from a time-series file: the value of one metric at one time. Example:
dissolved oxygen 41 % at 12.5 h. A reading can have no number.

**Assay result**:
An observation that a laboratory reports for one sample. Example: glucose 4.2 g/L in the
sample at 12 h. It is a number, a limit such as "less than 0.1 g/L", or text. A person
uploads assay results in a file, the assay sheet, or enters them one at a time.

**Value condition**:
The kind of entry that the file has for a reading. A curation does not change it.

- `finite`: a number.
- `nan`: "not a number".
- `pos_inf`: positive infinity.
- `neg_inf`: negative infinity.
- `blank`: an empty cell.
- `invalid_lexical`: text that fermPlot cannot read as a number.

_Avoid_: quality, status, flag

**Quality**:
A label on one observation that tells fermPlot whether to use it.

- `good`: plots and calculations use the value.
- `suspect`: a check failed or a person doubts the value. Plots show it. A response uses
  it only if the method of the response includes suspect values.
- `bad`: plots do not show the value unless a person asks for it. No response uses it.

When fermPlot reads a time-series file, it gives each reading `good` or `suspect`. After
that, only a scientist changes the quality of a reading. Only a scientist sets `bad`. For
an assay result, the assay sheet or the person who enters the result gives the quality.
Nothing changes it later. The value condition tells you whether a number exists.

## How data enters a run

**Source**:
One uploaded file, as it applies to one run. Example: the bioreactor export of run R-12.
A time-series source gives readings. An assay source is an assay sheet, and it gives
assay results. If one file holds data for two runs, fermPlot makes one source for each
run. An assay result that a person enters by hand has no source.

**Channel**:
One series of values in a source. Example: the dissolved oxygen column of a bioreactor
export. An assay source has one channel, which holds all its assay results.

**Acquisition**:
The observations of one run that come from one of these:

- one channel of a time-series source;
- one assay source;
- one assay result that a person entered by hand.

fermPlot shows the observations of each acquisition separately. Example: two pH probes in
one vessel give two channels. Thus the run has two acquisitions of pH, and a plot shows
two pH series. A response uses one acquisition for each run.

**Technical replicate**:
One of two or more observations of the same quantity on one run at the same time. Nobody
repeats the fermentation. A person or an instrument measures again. Examples:

- three injections from one HPLC vial;
- an OD value that a person measures again on one sample;
- the offline pH of a sample and the online pH at the same time.

fermPlot stores each technical replicate as a separate observation and does not average
them. A response uses one of them. If the response cannot tell which one, its result is
`ambiguous`.

**Ingestion**:
The step in which fermPlot reads the file of a source and stores its observations. It
starts after each upload. To **reprocess** a source is to ingest it again.

**Generation**:
All the observations that one successful ingestion of one source made. A successful
reprocess makes a new generation, and fermPlot deletes the old generation. A failed
reprocess leaves the current generation. Thus a source has one generation at a time.
Example: an upload on Monday makes the first generation. A reprocess on Tuesday makes a
new generation, and fermPlot deletes the first.
_Avoid_: version, batch, import

**Metric mapping**:
The metric and the unit that fermPlot gives to one channel. Example: the column "DO [%]"
holds dissolved oxygen in %. A metric mapping can instead tell fermPlot to ignore the
channel.

**Unit evidence**:
The facts that show why fermPlot gave a channel its unit. Example: the header
"Glucose [g/L]".

**Layout profile**:
A description of how to read one type of lab file. It gives the facts that the file does
not make clear. These are its file format, its header, its units, its number format and
the purpose of each column.

**Source profile**:
The rules that a workspace keeps for one type of lab file. It holds a layout profile and,
optionally, a channel rule for each channel. A channel rule gives the metric and the unit
of a channel, or tells fermPlot to ignore the channel. Each change makes a new numbered
revision of the source profile. A person approves or rejects each revision one time. For
an upload, a person selects an approved revision.
_Avoid_: template, parser config, import preset

**Layout fingerprint**:
A short code that fermPlot calculates from the header of a file and from other parts of
its layout. fermPlot uses it to suggest the source profiles that fit a new file. A person
selects one of the suggested source profiles.

## Stored forms and corrections

**Layer**:
One of three forms of a reading, from the file to the plot. An assay result has no
layers.

- **Raw**: the reading as the file gave it, with its row and column in the file.
- **Normalized**: the reading after fermPlot identified its metric and its unit, where
  that was possible.
- **Curated**: the normalized reading with the curations of a scientist. fermPlot plots
  this form and uses it in calculations.

A reading whose metric or unit fermPlot cannot identify has no curated form. "Curated"
does not tell you that a person examined the reading.

**Curation**:
A recorded action of a scientist on the readings of a run. The actions are:

- mark a reading `suspect` or `bad`, or remove that mark;
- change the number of a reading;
- change the metric of a channel, after which fermPlot reprocesses the source;
- add a deviation note;
- reverse an earlier curation.

fermPlot stores each curation apart from the reading, and the reading from the file stays
unchanged. Each plot and each calculation uses the reading with its curations. A
reprocess applies each curation again to the new generation. If fermPlot cannot apply a
curation again, it records the reason. A scientist cannot reverse a reversal. No curation
changes an assay result.

**Deviation note**:
A note that a scientist adds to readings to record something unusual. It changes no
value. Example: "foam-over at 30 h".

**Data revision**:
A counter on a run. It increases by one each time a saved change alters the data that
fermPlot uses to plot or to compare the run. One change increases it one time, even if
the change alters many observations. These changes increase it:

- a new generation;
- a curation that changes a number, a quality or a metric;
- a change to an event, a phase, a sample or an assay result;
- a change to the time origin;
- a person declares that the 0 h of a source is the 0 h of the run, or withdraws that
  declaration.

A change to the name, the description or the status of the run does not increase it. A
deviation note does not increase it. fermPlot stores only the current data. It cannot
show the data of an earlier data revision.
_Avoid_: version, updated-at, ETag

**Audit trail**:
The permanent list of changes to data. Each change adds one entry with the values before
and after the change. fermPlot does not change or delete an entry. Only an admin can open
the audit trail of a workspace. fermPlot never uses the audit trail to draw plots or to
calculate results.
_Avoid_: audit ledger, audit log

**Run status**:
A label on each run. It tells you whether an ingestion succeeded for the run, and
whether an admin archived the run. It does not describe the fermentation.

- `draft`: a new run, before an ingestion succeeds. The run can already hold assay
  results that a person entered by hand. A run that a scientist restored from `archived`
  can also be `draft`.
- `completed`: an ingestion succeeded, and the run holds at least one observation. The
  fermentation can still be in progress.
- `archived`: an admin set the run aside. fermPlot does not delete it. It keeps its
  data, its study and its planned unit. The calculations of a study leave it out, and a
  person cannot add it to the design of a study. A scientist can restore it.
- `running`: no run has this status. fermPlot reserves it for data that arrives during
  the fermentation.

## Species balances

**Species**:
What a balance counts, such as glucose, ethanol or biomass. A metric that reports an
amount can name the species it measures.

**Ingredient**:
What a lab weighs out, such as ammonium sulfate. One mole of ammonium sulfate gives two
moles of ammonium. Closure counts an unassayed ingredient as used up if the cells use it.

**Composition**:
A formula with its charge and, for an empirical formula, its ash fraction. A molecular
formula uses whole counts and `·`, `*` or `.` between parts, such as the water of a hydrate.
An empirical formula uses decimal counts per carbon mole. Without a formula, a composition
can give **element fractions**, such as grams of carbon or nitrogen per gram of ingredient.
The **ash fraction** is the share of dry mass the formula does not describe.

**Degree of reduction**:
The moles of electrons one mole gives up on oxidation to CO2, H2O, NH3, phosphate and
sulfate. For those elements it is `4C + H - 2O - 3N + 5P + 6S - charge`. K, Na, Mg, Ca and
Cl contribute by their fixed valence. Element fractions and formulas with other elements
have no degree of reduction here.

**Solution**:
A liquid a lab makes for a run, such as a medium, feed, base or inoculum.

**Addition**:
A quantity that enters the vessel at a stated time. A balance takes the mass of each
species in the addition, such as the glucose in a bolus.

**Calibration**:
A conversion from optical density to dry cell weight for one lab and instrument.

**Species balance**:
An account of one species over an interval. The terms are the amounts at the start and
end and the amounts delivered, withdrawn in samples or removed by another route.

**Closure**:
What stayed in the vessel and what left it, divided by what went in. For carbon, nitrogen
or electrons, each species contributes its share of that quantity. Electron closure counts
net oxygen uptake with what left, at four moles of electrons per mole of oxygen.
A result near one means the totals agree for the terms counted.

**Broth** and **liquid**:
Broth is the liquid and cells in the vessel, excluding gas. Liquid is the cell-free part.
The **liquid fraction** is the liters of liquid per liter of broth, above zero and at most
one. Multiply a liquid-basis concentration by this fraction to get a broth-basis value.

**Working volume** and **gas hold-up**:
Working volume is the broth volume. Its series names its source, such as a probe, mass
over density, a controller, or a reconstruction from additions and withdrawals.
Gas hold-up is the gas share of the aerated volume. Gas raises the measured level.
_Avoid_ for working volume: level, fill volume

## Studies

**Study**:
A set of runs that a scientist plans and compares. A study has a design: its factors,
its planned units and their factor values. The UI, the API and the code say `experiment`
for a study, never for a run.
_Avoid_: campaign, project

**Factor**:
A process input that a study changes on purpose. A factor is numeric, such as
temperature or feed rate, or categorical, such as strain.

**Planned unit**:
One fermentation that the design of a study plans, with its factor values. At most one
run fills a planned unit at one time. Example: a design with three fermentations at
30 °C and three at 37 °C has six planned units.
_Avoid_: design unit, experimental unit

**Factor value**:
The value of one factor for one planned unit. The planned factor value is the value that
the design specifies. The recorded factor value is the value that a person recorded.
Example: planned 30 °C and recorded 29.6 °C for planned unit 4. Both stay with the
planned unit if a different run fills it.
_Avoid_: condition, level, setpoint

**Replicate**:
One of two or more planned units that have the same planned factor values. Each
replicate has its own run.
_Avoid_: biological replicate

**Replicate kind**:
A declaration that a scientist makes for each planned unit, also for a planned unit that
has no replicate. It tells fermPlot how to count the run of the planned unit when it
calculates the effects of the factors.

- `independent`: the run shares no preparation, such as a seed culture, with another run
  of the study. The calculation counts the run one time.
- `grouped`: the run shares a preparation with other runs. Example: three vessels that
  share one seed culture. The scientist gives these planned units the same replicate
  group, which is a name. The calculation counts the group one time, with the mean of
  the response results of its runs.
- `unspecified`: the value of a new planned unit. fermPlot calculates no factor effects
  while a planned unit is `unspecified`, or is `grouped` with no replicate group.

**Binding**:
The link between one run and one planned unit. A scientist makes it when the scientist
assigns the run to the planned unit. When a scientist removes the run, fermPlot ends the
binding and keeps it as history.

**Reference run**:
A run that a study shows for comparison. The run does not belong to that study.

**Study status**:
A label on a study that tells you where the study is in its life. A scientist can change
the design while the study is `planned` or `active`.

- `planned`: the study has not started.
- `active`: the study has started. A scientist starts it. The first run that a scientist
  assigns to a planned unit, or moves into the study, also starts it.
- `completed`: a scientist wrote a conclusion and completed the study. Nobody can change
  the design until a scientist opens the study again. An admin can also give this status
  to a `legacy` study.
- `archived`: an admin set the study aside. fermPlot does not delete it. An admin can
  restore it.
- `legacy`: a person made the study before fermPlot had study designs. It stays `legacy`
  until an admin gives it one of the other statuses.

**Completion snapshot**:
A copy that fermPlot stores each time a scientist completes a study. It holds the
conclusion, the design, the runs and the response results at that moment. It also lists
each missing result that the scientist confirmed, with the reason. Later changes to the
study do not change the copy.

## Responses

**Response**:
A quantity that a study compares across its runs, with the method that calculates it.
Examples: maximum titer, glucose uptake rate in the feed phase. A change to the method
makes a new version of the response. One response of a study is its primary response.
The results of the study mark it "Primary".

**Response result**:
The value of one response for one run. Example: maximum titer 4.1 g/L for run R-12. If
no value exists, the response result is one of three reasons:

- `missing`: the run has no value that the method can use.
- `incompatible`: the method cannot use the values of the run. Example: fermPlot cannot
  convert their unit to the unit of the response.
- `ambiguous`: two or more values fit, and the method cannot select one. Example: two
  observations at the same time.

**Response job**:
The background work that calculates one response result.

**Retained inputs**:
The data that fermPlot keeps for one response result: the observations that the method
used, the time interval, the units and the method. A person can use them to examine the
calculation or to do it again.

## Artifacts and boards

**Artifact**:
A chart, a table of response results, a summary number of one response (KPI) or a text
that a workspace keeps.

**Artifact version**:
The settings of an artifact at one time. Example: the runs and the metrics that a chart
shows. A change to the settings makes a new artifact version.

**Saved output**:
The chart, table, number or text that fermPlot makes from one artifact version at one
time. fermPlot stores it with a list of the data that it used. A refresh makes a new
saved output for the same artifact version. The API calls a saved output a
`materialization`.

**Board**:
An ordered arrangement of artifacts with captions. A grid board shows its artifacts side
by side. A document board shows them in sequence, as a report. Each item on a board shows
the newest saved output of its artifact, or one saved output that the author selected. A
board shows only saved outputs.

**Report edition**:
A fixed copy of a document board. fermPlot makes it when a scientist publishes the board
as a report. It holds the saved outputs, their sequence and their captions as they were
at that moment. It also holds each citation: a link from a statement in the text to the
saved output that supports it. Later changes to the board, its artifacts or their data do
not change the edition. All members of the workspace can read it.
_Avoid_: report publication, snapshot
