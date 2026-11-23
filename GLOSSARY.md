# fermPlot glossary

The words fermPlot uses for fermentation data and for the work that people do on it. Each
concept has one term. The words after _Avoid_ are other names for that concept: do not
use them for it in code, UI text or documentation.

The entries are in the sequence in which a scientist meets them.

## Runs

**Workspace**:
The team that owns private data: its runs, studies, artifacts and boards. A person works
in one workspace at a time.
_Avoid_: tenant, project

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
One reading of one metric at one time on one run, from a time-series file. Example:
dissolved oxygen 41 % at 12.5 h. An observation can have no number.
_Avoid_: data row

**Assay result**:
A result that a laboratory reports for one sample. It is a number, a limit such as "less
than 0.1 g/L", or text. A person uploads assay results in an assay sheet or enters them
one at a time. An assay result can also point to an observation. Then the two are the
same reading, and fermPlot counts the reading one time.

**Value condition**:
What the file gave in the place of the number of an observation. A curation does not
change it.

- `finite`: a number.
- `nan`: "not a number".
- `pos_inf`: positive infinity.
- `neg_inf`: negative infinity.
- `blank`: an empty cell.
- `invalid_lexical`: text that fermPlot cannot read as a number.

_Avoid_: quality, status, flag

**Quality**:
A label on one observation or one assay result that controls its use.

- `good`: fermPlot uses the value.
- `suspect`: a check failed or a person doubts the value. Default plots show it.
- `bad`: default plots and default calculations do not use the value.

For an observation, the first quality is `good` or `suspect`, from automatic checks.
Only a scientist can then change it, and only a scientist sets `bad`. For an assay
result, the assay sheet or the person who enters the result gives the quality, and
nothing changes it later. Quality does not tell you that a number exists: the value
condition does.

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
The identity of one stream of readings on one run. Each channel of a time-series source
has one acquisition, and each assay source has one. Each assay result that a person
enters by hand has its own acquisition. An assay result that points to an observation
uses the acquisition of that observation. If two probes measure the same metric,
calculations use the acquisition to keep their readings apart.

**Ingestion**:
The work that reads a source and makes its observations or its assay results. To
**reprocess** a source is to ingest it again.

**Generation**:
All the observations or assay results that one successful ingestion of one source made.
A successful reprocess makes a new generation, and fermPlot deletes the old generation.
A failed reprocess leaves the current generation. Thus a source has one generation at a
time.
_Avoid_: version, batch, import

**Metric mapping**:
The record of how fermPlot reads one channel. It gives the metric and the unit of the
channel when fermPlot knows them. It can also say that fermPlot ignores the channel.

**Unit evidence**:
The facts that show why fermPlot gave a channel its unit.

**Layout profile**:
A description of how to read one lab file. It gives the facts that the file does not make
clear: its container, its header, its units, its number format and the purpose of each
column.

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
One of three stored forms of an observation. An assay result has no layers.

- **Raw**: the reading as the file gave it, with its row and column in the file.
- **Normalized**: the reading after fermPlot identified its metric and its unit, where
  that was possible.
- **Curated**: the reading that fermPlot plots and uses in calculations.

An observation whose metric or unit fermPlot cannot identify has no curated form.
"Curated" does not tell you that a person examined the reading.

**Curation**:
A recorded action of a scientist on the observations of a run. The actions are:

- mark an observation `suspect` or `bad`, or remove that mark;
- change the number of an observation;
- change the metric of a channel, after which fermPlot reprocesses the source;
- add a deviation note;
- reverse an earlier curation.

fermPlot keeps the reading that ingestion made and applies the curations each time it
reads the observation. A curation stays in effect after a reprocess. A scientist cannot
reverse a reversal. No curation changes an assay result.

**Deviation note**:
A note that a scientist adds to observations to record something unusual. It changes no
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

**Run status**:
The state of the record of a run in fermPlot. It does not describe the fermentation.

- `draft`: a new run. It usually holds no data. It can hold data: assay results that a
  person entered by hand, or the data of a run that a person restored from `archived`.
- `completed`: an ingestion succeeded, and the run holds an observation or an assay
  result. It does not tell you that the fermentation has ended.
- `archived`: the run is out of use. fermPlot does not delete it. It keeps its data and
  its study. A person cannot add it to the design of a study.
- `running`: for data that arrives during the fermentation. No part of fermPlot sets
  this status yet.

## Studies

**Study**:
A set of runs that a scientist plans and compares. A study has a design: its factors,
its planned units and their conditions. The UI, the API and the code say `experiment`
for a study.
_Avoid_: campaign, project

**Factor**:
A process input that a study changes on purpose. A factor is numeric, such as
temperature or feed rate, or categorical, such as strain.

**Planned unit**:
One place for a run in the design of a study. At most one run fills a planned unit at
one time. Example: three planned repeats at 30 °C are three planned units.
_Avoid_: design unit, experimental unit

**Condition**:
The value of one factor for one planned unit. A planned condition is the value that the
design specifies. A recorded condition is the value that a person recorded. Example:
planned 30 °C and recorded 29.6 °C for planned unit 4. The two kinds stay with the
planned unit if a different run fills it. A condition is not a full combination of
factor values.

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
The data that fermPlot keeps for one response result: the observations or assay results
that the method used, the time interval, the units and the method. A person can use them
to examine the calculation or to do it again.

## Saved outputs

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

**Report publication**:
A fixed edition of a document board. It holds the saved outputs, their sequence, their
captions and their citations as the publisher examined them. Later changes to the board,
its artifacts or their data do not change the edition. All members of the workspace can
read it.

## People and access

**Principal**:
The person or program that acts. A person signs in. A program holds an API key, or it
acts as the user who gave it access.
_Avoid_: account, tenant user

**Membership**:
The record that gives one principal one role in one workspace.

**Role**:
The set of actions that a membership permits. Each role includes the actions of the role
before it.

- `viewer`: reads the data of the workspace.
- `technician`: also uploads and reprocesses sources, sets metric mappings, and records
  events, phases, samples and assay results.
- `scientist`: also curates, starts and completes studies, calculates responses and
  saves artifacts.
- `admin`: also does all other actions in the workspace and reads its audit ledger.

**Platform data**:
Data that no workspace owns: the catalog, the roles, the settings and the user accounts.
It is the same for every workspace.

**Platform admin**:
The role that permits changes to platform data. It is separate from the workspace
roles: a workspace `admin` is not a platform admin.

**Audit ledger**:
The permanent list of changes to data. Each change adds one entry with the values before
and after the change. fermPlot does not change or delete an entry. The audit ledger is
evidence for people. fermPlot does not read it to show product data.
