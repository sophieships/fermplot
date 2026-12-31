# fermPlot glossary

Canonical domain and system vocabulary across code, UI copy, and docs. Avoid terms after
_Avoid_.

## Workspaces and identity

- **Workspace:** isolated team area within one deployment owning private runs, experiments,
  files, observations, artifacts, boards, reports, and receipts; selected solely by
  `X-Workspace-ID`. _Avoid_: tenant, project.
- **Role:** hierarchical workspace membership permission:
  - `viewer`: reads workspace data.
  - `technician`: uploads files, imports observations, records samples/assays/events, and
    authors artifacts and boards.
  - `scientist`: edits run records, curates observations, plans/analyzes experiments, and
    publishes reports.
  - `admin`: archives runs/experiments, revokes workspace credentials, and reads audit logs.
  Global catalog and deployment changes require a separate platform admin role.
- **System identity:** internal service principal refreshing stale response results within
  the owning workspace (no API key or membership).
- **Catalog:** deployment-wide reference list of versioned metrics and units plus global
  organisms and chemical species.

## Runs and sampling

- **Run:** one fermentation in one vessel, belonging to one workspace and zero or one home
  experiment. _Avoid_: experiment, batch, trial.
- **Seed train:** runs connected by inoculations. A seed source is the run, vial, or cell
  bank that directly inoculated another run. Each vessel keeps its own clock.
- **Organism / Strain:** cultured species keyed by NCBI Taxonomy ID; free-text strain
  (e.g., `CHO-K1`) requires an organism first.
- **Operation mode:** bioreactor regime (`batch`, `fed_batch`, `continuous`, `perfusion`).
- **Time origin / Clock alignment:** 0 h reference timestamp for a run (explicitly declared
  or earliest timestamped ingestion); aligning absolute events onto elapsed-only sources
  requires both a declared origin and a recorded clock alignment.
- **Event / Phase / Trigger:** operational milestone (catalog code + source label), named
  time interval, or criterion initiating a feed/transfer/induction.
- **Sample / Aliquot / Injection / Repeat ordinal:** withdrawn broth aliquot, analytical
  subsample, single instrument reading, and positive integer ordering repeats.
- **Run status:** operational record state independent of biology: `draft` (no stored
  measurements), `completed` (holds stored data), `archived` (excluded from calculations
  and new bindings), `running` (reserved, unused by writes).

## Observations and quality

- **Metric / Unit:** physical quantity (e.g., dissolved oxygen, glucose; _Avoid_: parameter,
  variable, signal) and its measurement unit (_Avoid_: scale).
- **Observation:** one recorded value on a run — either a time-series **reading** or an
  offline **assay result** (finite, censored `< LLOQ`, text, or structured). _Avoid_:
  measurement, data row.
- **Titer:** product concentration/activity, reported by basis: concentration (g/L), cell
  content (g/g DCW), mass fraction (wt%), or active titer (e.g., U/mL).
- **Value condition:** lexical parse class preserved on readings (`finite`, `nan`,
  `pos_inf`, `neg_inf`, `blank`, `invalid_lexical`). _Avoid_: quality, status, flag.
- **Quality:** eligibility label: `good` (included everywhere), `suspect` (shown in default
  plots, excluded from responses unless requested), `bad` (excluded from plots and responses).

## Data ingestion and storage

- **Source / Channel / Acquisition:** uploaded file scoped to one run; one time-ordered
  series within a source; one logical stream of observations (a channel, mapped multi-file
  probe, assay source, or grouped manual assays). Two probes measuring the same metric form
  separate acquisitions.
- **Technical replicate:** repeated measurement on the same run at the same time (stored
  separately for assays; duplicate absolute timestamps refused within a time-series channel).
- **Ingestion / Generation:** asynchronous parse/resolve/write pipeline; one successful
  ingestion commits a complete generation atomically and replaces the prior one
  (_Avoid_: version, batch, import).
- **Metric mapping / Unit evidence:** assignment of a channel to a catalog metric/unit (or
  ignore) plus its recorded provenance (e.g., column header or approved catalog plan).
- **Layout profile / Source profile / Layout fingerprint:** declarative tabular parser spec;
  versioned workspace record pairing a layout with channel rules approved once against a
  preview (_Avoid_: template, parser config, import preset); deterministic structural hash
  matching uploads to approved profiles.
- **Layer:** three time-series representations: **raw** (verbatim text/cell), **normalized**
  (canonical unit), and **curated** (normalized + active scientist curations; read by
  plots/exports/calculations).
- **Curation:** auditable, reversible scientist action (quality change, value override,
  metric remap triggering reprocess, deviation note, or non-reversible reversal) that never
  overwrites raw/normalized layers.
- **Data revision:** monotonic per-run integer incremented on scientific-input changes
  (not renames, status changes, or deviation notes). _Avoid_: version, updated-at, ETag.
- **Audit trail:** append-only database record of state-changing commands with actor and
  snapshots (application role has insert/read only). _Avoid_: audit ledger, audit log.

## Material balances and stoichiometry

- **Species / Ingredient / Composition:** tracked chemical/biological component; weighed
  medium/feed reagent (unassayed ingredients count as consumed only when `used_by_cells`
  is `yes`); specified via molecular formula, empirical formula + ash fraction, or explicit
  element mass fractions.
- **Degree of reduction (`γ`):** available electron equivalents per mole upon oxidation to
  CO₂, H₂O, NH₃, phosphate, and sulfate (`4C + H − 2O − 3N + 5P + 6S + K + Na + 2Mg + 2Ca − Cl − charge`).
- **Solution / Bottle scale / Calibration:** declared liquid feed/base/medium stream
  (channel, gravimetric bottle scale with explicit tare resets, or discrete additions);
  run-scoped OD-to-DCW conversion (`g_per_l_per_unit`).
- **Species balance / Closure:** unsteady-state mass account over an interval; elemental
  net-conversion ratio (`formed / consumed`) or broth-mass inventory ratio (`calculated /
  measured`), always paired with signed unaccounted deficit.
- **Broth / Liquid / Liquid fraction (`φ`):** gas-free cells + supernatant; cell-free
  supernatant; volume ratio `φ ∈ (0, 1]` converting liquid-basis to broth-basis
  concentration.
- **Working volume / Gas hold-up:** ungassed broth volume (_Avoid_: level, fill volume)
  with declared source; gas volume fraction raising a level probe above working volume.

## Experiments, analysis, and evidence

- **Experiment:** planned collection of runs evaluating factor effects ("study" in older
  payloads). _Avoid_: campaign, project.
- **Factor / Planned unit / Factor value / Treatment:** numeric or categorical variable;
  design slot holding at most one bound run (_Avoid_: design unit, experimental unit);
  planned vs recorded setting (recorded never silently inherits planned; _Avoid_:
  condition, level, setpoint); runs sharing identical complete planned factor values.
- **Replicate kind:** `independent` (one experimental unit), `grouped` (shared seed train
  averaged on analysis scale into one unit), or `unspecified` (blocks inferential fits).
- **Binding / Reference run / Experiment status:** run-to-unit link (history retained on
  unbind); external comparison-only run excluded from fits; lifecycle state (`planned`,
  `active`, `completed` with frozen snapshot, `archived`).
- **Analysis plan / Analysis choice:** immutable versioned modeling declarations (marked if
  revised after published results or as a correction); code-registered rule classified as
  **guarantee**, **default**, or **declaration**.
- **Response / Response result:** versioned scalar or balance calculation (one primary per
  experiment); outcome (`value`, `bounded`, `missing`, `incompatible`, `ambiguous`) with
  closed reason codes and **retained inputs** for deterministic replay.
- **Artifact / Saved output / Board / Report edition:** saved workspace chart, table, KPI,
  Effects outcome, or Markdown note (each edit makes an immutable version); frozen
  rendered payload (`materialization`); ordered layout pinning or following saved outputs;
  immutable human-published report edition (_Avoid_: snapshot).
