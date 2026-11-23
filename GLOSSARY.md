# fermPlot glossary

The words fermPlot uses for fermentation data and for the work that people do on it. Each
concept has one term. The words after _Avoid_ are other names for that concept: do not
use them for it in code, UI text or documentation.

The entries are in the sequence in which a scientist meets them.

## Workspaces and runs

**Workspace**:
The team that owns private data: its runs, studies, artifacts and boards. A person works
in one workspace at a time.
_Avoid_: tenant, project

**Role**:
The set of actions that a person can do in one workspace. Each role includes the actions
of the role before it.

- `viewer`: reads the data of the workspace.
- `technician`: also adds data to runs.
- `scientist`: also corrects data, and plans and analyzes studies.
- `admin`: also manages the workspace and reads its audit trail.

**Run**:
One fermentation in one vessel. A run belongs to one workspace. It belongs to one study
or to no study.
_Avoid_: experiment, batch, trial

**Time origin**:
The moment that is 0 h for a run. fermPlot counts the elapsed time of all the data of the
run from it. A person declares the time origin, or fermPlot uses the earliest time in the
data of the run. A run whose files give only elapsed time has no time origin.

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
A quantity that fermPlot records for a run. Examples: biomass, glucose, dissolved oxygen.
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
An observation that a laboratory reports for one sample. It is a number, a limit such as
"less than 0.1 g/L", or text. A person uploads assay results in an assay sheet or enters
them one at a time. An assay result can also point to a reading. Then the two are the
same observation, and fermPlot counts it one time.

**Value condition**:
What the file gave in the place of the number of a reading. A curation does not change
it.

- `finite`: a number.
- `nan`: "not a number".
- `pos_inf`: positive infinity.
- `neg_inf`: negative infinity.
- `blank`: an empty cell.
- `invalid_lexical`: text that fermPlot cannot read as a number.

_Avoid_: quality, status, flag

**Quality**:
A label on one observation that controls its use.

- `good`: fermPlot uses the value.
- `suspect`: a check failed or a person doubts the value. Default plots show it.
- `bad`: default plots and default calculations do not use the value.

For a reading, the first quality is `good` or `suspect`, from automatic checks. Only a
scientist can then change it, and only a scientist sets `bad`. For an assay result, the
assay sheet or the person who enters the result gives the quality, and nothing changes
it later. Quality does not tell you that a number exists: the value condition does.

## How data enters a run

**Source**:
The data that one uploaded file gives to one run, with the rules that fermPlot uses to
read it. A source is a time-series source or an assay source. If one file holds data for
two runs, each run has its own source. An assay result that a person enters by hand has
no source.

**Channel**:
One series of values in a source. Example: the dissolved oxygen column of a bioreactor
export. An assay source is one channel that holds all its assay results.

**Acquisition**:
A set of observations of one run that come from the same place. The place is one of
these:

- one channel of a time-series source;
- one assay source;
- one assay result that a person entered by hand.

fermPlot does not mix the observations of two acquisitions. Example: two pH probes in
one vessel give two acquisitions, and fermPlot shows them as two series.

**Technical replicate**:
A second measurement of the same material. Nobody repeats the fermentation. A person or
an instrument repeats only the measurement. Examples:

- three injections from one HPLC vial;
- an OD measurement that a person repeats on one sample;
- the offline pH of a sample and the online pH at the same time.

fermPlot keeps each measurement as a separate observation and does not average them.

**Ingestion**:
The work that reads a source and makes its observations. To **reprocess** a source is
to ingest it again.

**Generation**:
All the observations that one successful ingestion of one source made. A successful
reprocess makes a new generation, and fermPlot deletes the old generation. A failed
reprocess leaves the current generation. Thus a source has one generation at a time.
_Avoid_: version, batch, import

**Metric mapping**:
The record of how fermPlot reads one channel. It gives the metric and the unit of the
channel when fermPlot knows them. It can also say that fermPlot ignores the channel.

**Unit evidence**:
The facts that show why fermPlot gave a channel its unit.

**Layout profile**:
A description of how to read one lab file. It gives the facts that the file does not make
clear. These are its container, its header, its units, its number format and the purpose
of each column.

**Source profile**:
The rules that a workspace keeps for one type of lab file: a layout profile and,
optionally, a rule for each channel. Each change makes a new numbered revision. A person
approves or rejects each revision one time. A person selects an approved revision for an
upload.
_Avoid_: template, parser config, import preset

**Layout fingerprint**:
A short code that fermPlot calculates from the header of a file and from other parts of
its layout. fermPlot uses it to suggest the source profiles that fit a new file. A person
selects one.

## Stored forms and corrections

**Layer**:
One of three stored forms of a reading. An assay result has no layers.

- **Raw**: the reading as the file gave it, with its row and column in the file.
- **Normalized**: the reading after fermPlot identified its metric and its unit, where
  that was possible.
- **Curated**: the reading that fermPlot plots and uses in calculations.

A reading whose metric or unit fermPlot cannot identify has no curated form. "Curated"
does not tell you that a person examined the reading.

**Curation**:
A recorded action of a scientist on the readings of a run. The actions are:

- mark a reading `suspect` or `bad`, or remove that mark;
- change the number of a reading;
- change the metric of a channel, after which fermPlot reprocesses the source;
- add a deviation note;
- reverse an earlier curation.

fermPlot keeps the reading that ingestion made and applies the curations each time it
reads the reading. A reprocess applies each curation again to the new generation. If
fermPlot cannot apply a curation again, it records the reason. A scientist cannot
reverse a reversal. No curation changes an assay result.

**Deviation note**:
A note that a scientist adds to readings to record something unusual. It changes no
value.

**Data revision**:
A counter on a run. It increases by one each time a saved change alters the data that
fermPlot uses to plot or to compare the run. One change increases it one time, even if
the change alters many observations. These changes increase it:

- a new generation;
- a curation that changes a number, a quality or a metric;
- a change to an event, a phase, a sample or an assay result;
- a change to the time origin, or to the time alignment of a source.

A change to the name, the description or the status of the run does not increase it. A
deviation note does not increase it. fermPlot keeps only the current data, so it cannot
show the data of an earlier data revision.
_Avoid_: version, updated-at, ETag

**Audit trail**:
The permanent list of changes to data. Each change adds one entry with the values before
and after the change. fermPlot does not change or delete an entry. The audit trail is
evidence for people. fermPlot does not read it to show product data.
_Avoid_: audit ledger, audit log

**Run status**:
The state of the record of a run in fermPlot. It does not describe the fermentation.

- `draft`: a new run. It usually holds no data. It can hold data: assay results that a
  person entered by hand, or the data of a run that a person restored from `archived`.
- `completed`: an ingestion succeeded, and the run holds at least one observation. It
  does not tell you that the fermentation has ended.
- `archived`: the run is out of use. fermPlot does not delete it. It keeps its data and
  its study. A person cannot add it to the design of a study.
- `running`: for data that arrives during the fermentation. No part of fermPlot sets
  this status yet.

## Studies

**Study**:
A set of runs that a scientist plans and compares. A study has a design: its factors,
its planned units and their factor values. The UI, the API and the code say `experiment`
for a study.
_Avoid_: campaign, project

**Factor**:
A process input that a study changes on purpose. A factor is numeric, such as
temperature or feed rate, or categorical, such as strain.

**Planned unit**:
One place for a run in the design of a study. At most one run fills a planned unit at
one time. Example: three planned repeats at 30 °C are three planned units.
_Avoid_: design unit, experimental unit

**Factor value**:
The value of one factor for one planned unit. The planned factor value is the value that
the design specifies. The recorded factor value is the value that a person recorded.
Example: planned 30 °C and recorded 29.6 °C for planned unit 4. Both stay with the
planned unit if a different run fills it.
_Avoid_: condition, level, setpoint

**Replicate**:
One of two or more planned units that have the same planned factor values. Each
replicate has its own run. A scientist declares the replicate kind of each planned unit:

- `independent`: the planned unit is independent of all other planned units. A
  calculation of factor effects counts it as one unit.
- `grouped`: the planned unit is not independent of the other planned units in its
  replicate group. Example: three vessels that share one seed culture. The calculation
  combines the group into one unit and uses the mean of its runs.
- `unspecified`: not declared. fermPlot refuses to calculate factor effects.

_Avoid_: biological replicate

**Binding**:
The record that one run fills one planned unit. When a scientist removes the run from
the planned unit, fermPlot closes the binding and keeps it as history.

**Reference run**:
A run that a study shows for comparison. The run does not belong to that study.

**Study status**:
The state of a study. A person can change the design only while the study is `planned`
or `active`.

- `planned`: the study has not started.
- `active`: the study has started. A scientist starts it, or the first binding starts
  it.
- `completed`: the study is closed. A scientist completes an active study with a
  conclusion, and can open it again. An admin can also give this status to a `legacy`
  study.
- `archived`: the study is out of use. fermPlot does not delete it. An admin archives
  it and can restore it.
- `legacy`: the study is older than study planning, and an admin has not given it one
  of the other statuses.

**Completion snapshot**:
The fixed record that fermPlot makes each time a scientist completes a study. It holds
the conclusion, the design, the runs and the response results that exist at that moment.
It also holds the list of missing results that the scientist accepted, with the reason.

## Responses

**Response**:
A quantity that a study compares across its runs, with the method that calculates it.
Examples: maximum titer, glucose uptake rate in the feed phase. A change to the method
makes a new version of the response. One response of a study is its primary response.

**Response result**:
The outcome of one response for one run. It is a number, or one of three reasons that
no number exists:

- `missing`: the run has no value that the method can use.
- `incompatible`: the values do not fit the method.
- `ambiguous`: two or more values fit, and the method cannot select one.

**Response job**:
The background work that calculates one response result.

**Retained inputs**:
The data that fermPlot keeps for one response result: the observations that the method
used, the time interval, the units and the method. A person can use them to examine the
calculation or to do it again.

## Artifacts and boards

**Artifact**:
A chart, a response table, a summary number of one response (KPI) or a text that a
workspace keeps.

**Artifact version**:
One fixed definition of what an artifact shows. A change to the definition makes a new
version.

**Saved output**:
The fixed content that fermPlot makes for one artifact version at one time, with a
record of the data that it used. A refresh makes a new saved output for the same
version. The API calls a saved output a `materialization`.

**Board**:
An ordered arrangement of artifacts with captions. A board is a document or a grid.
Each item shows the newest saved output of its artifact, or one saved output that the
author selected. A board holds no observations and no results of its own.

**Report edition**:
A fixed copy of a document board, which a person publishes as a report. It holds the
saved outputs, their sequence, their captions and their citations as the publisher
examined them. Later changes to the board, its artifacts or their data do not change the
edition. All members of the workspace can read it.
_Avoid_: report publication, snapshot
