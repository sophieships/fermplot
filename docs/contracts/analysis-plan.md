# Experiment planning, analysis plans, and choices

Invariants for experiment design planning, immutable analysis plan revisions, organization analysis conventions, and the analysis choices register.

## Experiment planning and lifecycle

- **Single home experiment:** a run belongs to zero or one home experiment. Reference runs are compared without changing their home experiment or entering inferential fits.
- **Planned vs. recorded factor values:** planned factor values belong to the design unit; recorded factor values belong to the run binding and never inherit planned values when missing.
- **Execution bindings:** a planned unit holds zero or one active run binding; unbinding or moving runs preserves binding history. Assigning or moving the first run into a `planned` experiment transitions it to `active`.
- **Lifecycle transitions:** enforced by `EXPERIMENT_STATUS` (`backend/app/core/experiment_status.py`) and PostgreSQL triggers (`planned`, `active`, `completed`, `archived`). Milestone timestamps record the latest occurrence. Completing an experiment freezes a completion snapshot (design, runs, conclusion, available response cells, and Effects captures); editing a completed design requires reopening it first.
- **Owner directory:** lists workspace members eligible to own an experiment without email addresses, restricted to workspace scientists and admins.

## Organization analysis conventions

Each deployment stores immutable organization conventions in `analysis_convention_versions` (database triggers forbid updates and deletes; the highest version number is current). Version 1 defines a `0.95` confidence level (`α = 0.05` test level) and `0.80` target power.

## Analysis plans

An analysis plan stores an experiment's immutable, versioned analysis declarations, its canonical SHA-256 digest, and its pinned convention version.

### Pinning and revision history

- Creating an experiment leaves it unpinned. The first factor, planned unit, condition, response write, run binding/move, explicit start, or authored plan pins the current organization convention version.
- Duplicating an experiment starts a fresh analysis plan at revision 1 copying the source document and remapping factor codings to new factor IDs (without copying responses or response-scoped declarations).
- Authoring a revision (`PUT /api/experiments/{experiment_id}/analysis-plan`) requires scientist access, `Idempotency-Key`, and the current experiment `If-Match` ETag. Omitting the convention version retains the current pin; specifying a version requires the current organization version. Identical writes are no-ops.
- **Timing and correction labels:** a revision saved while the experiment has any published response pointer is marked **revised after results were available** (recording per-response earliest publication times). For revisions touching only response-scoped declarations (`equivalence_targets` or `response_limits`), timing is evaluated per affected response. A scientist can also mark any revision as a **correction** with evidence.

### Declarations

- **Primary question:** `difference_from_control` or `best_condition` (flagged missing when an active control exists alongside an optimizing primary response, without blocking calculation).
- **`effects_model`:** `main_effects`, `two_factor_interactions`, or `full_quadratic` (omit/null to use the design suggestion).
- **`factor_codings`:** per-factor `number` (requires numeric factor with finite decimal levels and at least two distinct non-center active non-validation levels) or `categories`, stored in immutable child rows with same-workspace composite keys.
- **`factor_strata`:** per-factor `whole_plot` or `sub_plot` for [balanced split-plot analysis](study-effects.md#balanced-split-plot-analysis).
- **`equivalence_targets`:** directed `(response, factor, level, reference_level)` contrasts with finite bounds (`low < 0 < high` for raw scale; `0 < ratio_low < 1 < ratio_high` for log scale).
- **`response_limits`:** finite `lower` or `upper` bounds (or both, with `lower < upper`; positive on log scale) in response units, plus `constrain_candidates` (default `false`) to enforce limits during [optimum search](study-effects.md#response-surfaces-predictions-and-confirmation-runs).
- **Retired responses:** new or modified targets/limits require an active response (`analysis_plan_retired_response_declaration`); existing declarations on a retired response can be carried forward unchanged or removed.
- **Effects capture on change:** before saving a revision that changes the model, coding, strata, convention pin, targets, or limits, the command captures the prior Effects outcome for each affected active response with published results. Inputs are loaded in one snapshot, fitted outside the write transaction, and verified by full-load digest under locks (`409 inputs_changed` with `Retry-After: 1` on drift).

## Analysis choices register

`GET /api/analysis-choices` exposes the code-owned register of every setting and fixed rule that affects a computed number or statistical claim (`backend/app/core/analysis_choices.py`).

- **Kinds:** `guarantee` (fixed invariant backed by named tests), `default` (versioned rule with fact names and pytest coverage; defaults never learn from past use), and `declaration` (user- or source-supplied fact).
- **Levels:** `organisation` (API spelling), `experiment`, `run`, `response`, and `view` (empty list for fixed code rules). Rules preceding results use only declared and recorded facts.
- **Choice records:** every published result, Effects read, and comparison carries `{key, value, origin, non_default}` where `origin` is `guarantee`, `default` (rule ID, version, facts), `convention`, `person` (actor, time, level), or `request` (live comparison selection).
- **Completeness guard:** unit tests verify that every opted-in specification/request model leaf belongs to a register entry or carries an explicit non-empty exclusion reason. Any new analysis threshold or setting must register an entry.
