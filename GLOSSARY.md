# Glossary

The terms fermPlot uses for what a fermentation scientist records and reads. One term per
concept; the synonyms listed under a term are not used in code, copy or documentation.

## Workspace

The owner of private product data: runs, studies, artifacts, boards and their evidence.
A person or service acts in one workspace at a time. Catalogue entries, roles and settings are not
owned by a workspace; they are **platform** data, global to every workspace. A
deployment serves one organisation, and its workspaces are that organisation's teams
(ADR-0011).
Not: tenant, organization, project.

## Principal, membership and role

A **principal** is whoever acts: a signed-in user, or a service principal that holds an
API key. The local MCP adapter acts as the user who issued its delegated credential. A
**membership** admits one principal to one workspace with one **role**: `viewer`,
`technician`, `scientist` or `admin`. A **platform admin** is a grant outside any
workspace that allows platform writes.
Not: account, tenant user.

## Run

One fermentation: a vessel, a start, a set of recorded channels, events and samples. A
run has a **lifecycle status**, one of `draft`, `running`, `completed`, `archived`.
`completed` means a curated generation of its observations exists, not that the
fermentation finished. **Archived** is a status, not a deletion: an archived run keeps its
observations and its study home and accepts no new binding.
Not: experiment, batch, trial.

## Organism and strain

An **organism** is what a run grew: one row of the global organism catalogue, platform
data with a code, a scientific name and an identifier in the Taxonomy database of the
National Center for Biotechnology Information (NCBI). Every row is a taxonomic species, and
the identifier is what published data joins on. A **strain** is free text on a run that
names the strain or cell line inside its organism, such as `K-12` or `CHO-K1`. A run has a
strain only when it has an organism: CHO-K1 cells are the organism Cricetulus griseus with
the strain `CHO-K1`.

## Observation

One recorded value at one time on one run: a concentration, a temperature, a pH. An
observation exists in three **layers** that describe the same reading:

- **Raw**: the value as it arrived, with its row and column in the source.
- **Normalized**: the reading after interpretation, with its resolved metric and unit.
- **Curated**: the reading a scientist sees and queries. A curated observation carries its
  own **value condition**.

## Value condition

Why a curated observation does or does not carry a number: `finite` (it does), `nan`,
`pos_inf`, `neg_inf`, `blank` or `invalid_lexical` (the source said why it does not).
Not: quality (see below), status, flag.

## Quality

A curator's judgement of a curated observation: `good`, `suspect`, `bad`. Quality is
authored; the value condition is observed.

## Generation

All the observations one ingestion of one source produced. Reprocessing a source produces
a new generation that **supersedes** the old one: the old generation's rows are deleted
in the same transaction, so readers see the current generation only.
Not: version, batch, import.

## Source

A file or feed a run's observations come from, and how it is interpreted: a time-series
upload, an assay sheet, a manual entry. A source has **channels**.

## Layout profile, source profile and layout fingerprint

A **layout profile** declares what a lab export's file cannot settle about itself: its
container, header, units, number format and the role of each column. An upload reads a
file under one, and the source keeps it in its interpretation.
A **source profile** is a workspace's reviewed layout for one kind of lab file, approved
once against the preview a person saw and reused for every file of that kind. It changes
by numbered **revisions**, each proposed, then approved or rejected once.
A **layout fingerprint** identifies a file's layout so that a new file can be matched to
a source profile; #2041 defines it.
Not: template, parser config, import preset.

## Channel

One stream of values inside a source: a parser column in a time-series file, the result
column of an assay sheet. An **acquisition** is the identity of one whole channel of one
source on one run; every observation and every assay result belongs to exactly one
acquisition, and an assay result belongs to an assay acquisition, never a time-series one.

## Metric and unit

A **metric** names what is measured (biomass, glucose, dissolved oxygen); a **unit** names
how (g/L, %, pH). Both are global catalogue entries with versions. A **metric mapping**
records which metric and unit a channel was resolved to, and the **unit evidence** that
justified it. Not: parameter, variable, signal.

## Event and phase

An **event** is something that happened to a run at a time (induction, feed, sample
taken). A **phase** is a named interval of a run (batch, fed-batch, stationary). Both are
authored; neither is an observation.

## Sample and assay result

A **sample** is material taken from a run at a time. An **assay result** is a value
measured on a sample off-line, later. Assay results are observations on an assay
acquisition.

## Species and ingredient

A **species** is a chemical a balance counts: glucose, ethanol, ammonium, carbon dioxide,
biomass. A metric that reports an amount names the species it is an amount of. An
**ingredient** is what a lab weighs out: glucose monohydrate, ammonium sulfate, yeast
extract. An ingredient with a formula gives a counted species, a fixed number of moles per
mole of ingredient: glucose monohydrate gives one glucose, ammonium sulfate gives two
ammonium. An ingredient with no formula has carbon and nitrogen fractions instead. An
ingredient nobody assays counts as used up.

## Composition and degree of reduction

The **composition** of a species or an ingredient is a formula with its charge and ash
fraction or, for an ingredient with no formula such as yeast extract or a peptone, its
**element fractions**: grams of carbon and of nitrogen per gram, as a certificate of
analysis gives them. A formula is **molecular**, with whole-number counts and `·`, `*` or
`.` before a part such as the water of a hydrate, or **empirical**, with decimal counts per
carbon mole, as for biomass. The **ash fraction** is the share of dry mass the formula does
not describe.

The **degree of reduction** is the moles of electrons one mole gives up when it is oxidised
to CO2, H2O, NH3, phosphate and sulfate: `4C + H - 2O - 3N + 5P + 6S - charge`, with K, Na,
Mg, Ca and Cl counted by their fixed valence. A run whose nitrogen source is nitrate needs
another reference. Element fractions, and a formula with any other element (Fe, Mn, Cu,
Zn), have no electron content.

## Solution and addition

A **solution** is a liquid made up for a run, such as a batch medium, a feed, a base or an
inoculum, with its composition written the way the lab writes it: "500 g/L glucose", "28 %
w/w ammonia", "10 g/L yeast extract". A line of a solution can name another solution. An
**addition** is a stated amount of a solution put into the vessel at a time: the batch
medium, the inoculum, a bolus.

## Calibration

A **calibration** turns optical density into dry cell weight for one lab and one
instrument.

## Species balance and closure

A **species balance** follows one species over an interval of a run in five **terms**:
**start** and **end**, the amounts in the vessel at the two ends of the interval;
**delivered**, what entered the vessel, such as feed, additions and oxygen from the gas;
**withdrawn**, what left in samples; and **removed**, what left by another route, such as
carbon dioxide in the off-gas.

**Closure** is the check that a run's observations agree. For carbon, nitrogen, electrons
or total mass, it is what stayed in the vessel and what left it (the end, withdrawn and
removed terms) divided by what went in (the start and delivered terms), each species
weighted by how much of the element a gram of it holds. For electrons, the oxygen taken up
counts with what left, 4 mol of electrons per mole, and not with what went in. Near 1,
nothing is missing and no measurement is far wrong; away from 1, a measurement is wrong or
a by-product was not measured.

## Broth, liquid and liquid fraction

**Broth** is what a vessel holds except its gas: the liquid and the cells. **Liquid** is
the cell-free part, what the supernatant of a centrifuged sample holds. A **liquid
fraction** is the litres of liquid in one litre of broth, above 0 and at most 1; a
concentration per litre of liquid times the liquid fraction is a concentration per litre
of broth.

## Working volume and gas hold-up

The **working volume** is the volume of broth in a vessel. Its series declares where it
comes from: a probe, a tared broth mass over a density, the controller's calculation, or a
reconstruction from additions and withdrawals. The **gas hold-up** is the share of an
aerated volume that is gas; it raises the level, so a gassed level is not a working
volume.
Not: level, fill volume.

## Study

A planned set of runs compared under a design: factors, conditions, design units and the
runs bound to them. A study has its own lifecycle (`planned`, `active`, `completed`,
`archived`, and `legacy` for a study from before planning existed that an admin has
not yet classified) and a **completion snapshot** that fixes what was compared.
Not: experiment (the table name is historical), campaign, project.

## Response

A quantity computed from a study's runs by a declared method, for example a peak titer or a
rate over a phase. A **response job** is a job that computes responses from
**retained inputs**: the exact observations, pinned by the run's **data revision** and the
catalogue's **fingerprint**, so a result can be reproduced.

## Data revision

A counter on a run that moves only when what a reader of its observations would see has
changed: a new generation, a curation, a phase or event edit, a new time origin. A reader at one revision
sees one consistent run. Not: version, updated-at, ETag.

## Command and receipt

A **command** is one requested change to a workspace's data, named by an **operation**
such as `run.archive` and an **idempotency key**, a string the client makes once per
intended change and sends again on every retry. A command that creates nothing, and whose
repeat stores what the first attempt stored, may come without a key; the server mints
one. A **receipt** is the durable record that
the command was applied: what it produced and the data revision it left. Retrying a
command returns its receipt. A command that is refused leaves no receipt.
Not: mutation, request id, transaction.

## Audit ledger

The append-only record of every command that changed data, with what
changed before and after.
The ledger is evidence; it is not consulted to answer a product read.

## Artifact, board and report

An **artifact** is a rendered, versioned output (a chart, a table) that cites the data
revisions it was built from. A **board** arranges artifacts. A **report publication**
freezes a board for readers outside the workspace.

## Curation

A scientist's authored change to curated observations: marking quality, adding a deviation
note, remapping a channel. Every curation is a recorded action that can be reversed.
Curation never changes a raw or normalized observation.
