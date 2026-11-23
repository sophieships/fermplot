# fermPlot glossary

The words fermPlot uses for fermentation data and for the work that people do on it. Each
concept has one term. Do not use the words after _Avoid_ in code, UI text or
documentation.

## The lab record

**Run**:
One fermentation in one vessel, from its start to its end. A run belongs to one workspace.
It belongs to one study or to no study.
_Avoid_: experiment, batch, trial

**Run status**:
The stage of a run in fermPlot: `draft`, `running`, `completed` or `archived`.

- `draft`: the run has no curated observations.
- `completed`: the run has curated observations. It does not tell you that the
  fermentation has ended.
- `archived`: the run is out of use. It is not deleted. It keeps its observations and its
  study. A new binding to an archived run is refused.
- `running`: the fermentation is in progress and its data arrives live. No part of
  fermPlot sets this status yet.

**Observation**:
One value of one metric at one time on one run. Example: glucose 4.2 g/L at 12.5 h.

**Layer**:
One of the three stored forms of the same observation.

- **Raw**: the value as the source gave it, with its row and column in the source.
- **Normalized**: the value after fermPlot identified its metric and its unit.
- **Curated**: the value that a scientist reads, plots and queries.

**Value condition**:
The reason that an observation has a number or has no number. The source decides it.

- `finite`: the observation has a number.
- `nan`, `pos_inf`, `neg_inf`: the source gave "not a number" or an infinite value.
- `blank`: the source cell was empty.
- `invalid_lexical`: the source cell held text that is not a number.

_Avoid_: status, flag

**Quality**:
A judgment of how much to trust a curated observation: `good`, `suspect` or `bad`.
Ingestion sets `good` or `suspect`. A curation can change the quality, and only a curation
sets `bad`. Quality is not the value condition: an observation with a number can be `bad`.

**Metric**:
The quantity that an observation measures. Examples: biomass, glucose, dissolved oxygen.
_Avoid_: parameter, variable, signal

**Unit**:
The scale of the number in an observation. Examples: g/L, %, pH.

**Catalog**:
The list of metrics and units. It is platform data, so every workspace uses the same
catalog.

**Event**:
Something that occurred on a run at one time. Examples: inoculation, induction, start of
feed. A person records an event. An event is not an observation.

**Phase**:
A named interval of a run. Examples: batch, fed-batch, stationary. A person records a
phase. A phase is not an observation.

**Sample**:
Material that a person took from a run at one time.

**Assay result**:
A value that a laboratory measured on a sample after the sample left the vessel. An assay
result is stored one time, not in three layers.

## Sources of data

**Source**:
One file or one manual entry that gives a run its data. The types are a time-series file,
an assay sheet and a manual entry.

**Channel**:
One series of values in a source. Examples: one column of a time-series file, the result
column of an assay sheet.

**Acquisition**:
The record of one complete channel of one source on one run. Each observation belongs to
one acquisition. An assay result belongs to an assay acquisition. The one exception is an
assay result that points to a curated observation: it uses the acquisition of that
observation.

**Ingestion**:
The work that reads a source and makes its observations. To **reprocess** a source is to
ingest it again.

**Generation**:
All the observations that one ingestion of one source made. When fermPlot reprocesses the
source, the new generation replaces the old generation, and fermPlot deletes the old
observations. Thus a source has one generation at a time.
_Avoid_: version, batch, import

**Metric mapping**:
The record that says which metric and which unit a channel has.

**Unit evidence**:
The facts that show why fermPlot gave a channel its unit.

**Layout profile**:
A description of how to read one lab file. It gives the facts that the file does not make
clear: its container, its header, its units, its number format and the purpose of each
column.

**Source profile**:
A layout profile that a workspace reviewed and approved for one type of lab file.
fermPlot uses it again for each file of that type. Each change is a new numbered
revision. A person approves or rejects each revision one time.
_Avoid_: template, parser config, import preset

**Layout fingerprint**:
A short code that fermPlot calculates from the layout of a file. Files with the same
layout have the same fingerprint. fermPlot uses the fingerprint to find the source profile
for a new file.

## Studies

**Study**:
A planned set of runs that a scientist compares. A study has a design: its factors, its
planned units and their conditions. The code, the database and the API paths call a study
an `experiment`.
_Avoid_: experiment, campaign, project

**Factor**:
A quantity that a study changes on purpose. A factor is a number or one of a list of
levels. Examples: temperature, feed rate, strain.

**Planned unit**:
One place in the design of a study. At most one run fills a planned unit at one time.
_Avoid_: design unit

**Condition**:
The value of one factor for one planned unit. Example: temperature 30 C for planned
unit 4. A condition is not a full combination of factor values.

**Binding**:
The link between one run and the planned unit that it fills.

**Study status**:
The stage of a study: `planned`, `active`, `completed`, `archived` or `legacy`.

- `planned`: the study has not started.
- `active`: the study has started. The first binding starts it.
- `completed`: a scientist wrote the conclusion and closed the study.
- `archived`: the study is out of use. It is not deleted.
- `legacy`: the study is older than study planning, and an admin has not given it one of
  the other statuses.

**Completion snapshot**:
The record that fermPlot makes when a scientist completes a study. It holds the
conclusion and the exact state of the data that the study compared. It does not change.

**Response**:
One number that fermPlot calculates from the observations of one run with a declared
method. Examples: the maximum titer, a rate during a phase.

**Response job**:
The background work that calculates responses.

**Retained inputs**:
The exact observations that a response job used, with the data revision of each run and
the state of the catalog. fermPlot keeps them so that a person can calculate the same
response again.

## Changes and their records

**Curation**:
A change that a scientist makes to curated observations. A curation sets the quality,
edits a value, changes the metric of a channel or adds a deviation note. fermPlot records
each curation, and a scientist can reverse it. A curation does not change a raw or a
normalized observation.

**Deviation note**:
A note that a scientist adds to observations to record something unusual. It changes no
value.

**Data revision**:
A counter on a run. It increases by one each time a change alters what a plot of the run
shows. Such changes are a new generation, a curation that changes a value, a quality or a
metric, a change to an event, a phase, a sample or an assay result, and a new time
origin. A change to the name, the description or the status of the run does not increase
it. A deviation note does not increase it.
_Avoid_: version, updated-at, ETag

**Command**:
One requested change to data.
_Avoid_: mutation, transaction

**Operation**:
The name of one type of command. Example: `run.archive`.

**Idempotency key**:
A text string that a client makes one time for one intended change. The client sends the
same string again on each retry of that change.
_Avoid_: request id

**Receipt**:
The stored record that fermPlot applied a command to the data of a workspace. It holds
the result and the revision that the change left. A retry of the command returns the same
receipt. A refused command leaves no receipt.

**Audit ledger**:
The permanent list of changes. Each command that changes data adds one entry with the
values before and after the change. No entry is changed or deleted. The audit ledger is
evidence for people. fermPlot does not read it to show product data.

## Saved outputs

**Artifact**:
A saved output together with the data that it shows. The types are a time-series chart, a
response table, a summary number of one response (KPI) and a text. Each change to an
artifact makes a new version, and an old version does not change. An artifact records the
data revisions of the runs that it used.

**Board**:
An arrangement of artifacts. A board holds no data of its own.

**Report publication**:
A fixed copy of a board at one moment. Later changes to the board, its artifacts or their
data do not change it. The members of the workspace read it.

## People and access

**Workspace**:
The owner of private data: runs, studies, artifacts and boards. A workspace is one team.
A principal works in one workspace at a time.
_Avoid_: tenant, project

**Platform data**:
Data that no workspace owns: the catalog, the roles, the settings and the user accounts.
It is the same for every workspace.

**Deployment**:
One installed copy of fermPlot with its own database. A deployment serves one
organization, and its workspaces are the teams of that organization.

**Principal**:
The person or program that acts. A principal is a signed-in user or a service principal
that holds an API key. A program that connects through the local MCP adapter acts as the
user who gave it access.
_Avoid_: account, tenant user

**Membership**:
The record that gives one principal one role in one workspace.

**Role**:
The set of actions that a membership permits. Each role includes the actions of the role
before it.

- `viewer`: reads the data of the workspace.
- `technician`: also uploads and reprocesses sources, and records events, phases, samples
  and assay results.
- `scientist`: also curates and runs analyses.
- `admin`: also does all other actions in the workspace and reads its audit ledger.

**Platform admin**:
A permission to change platform data. It is separate from the roles: a workspace `admin`
is not a platform admin.
