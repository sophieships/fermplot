# Experiment planning, analysis plans, and choices

Invariants for experiment design planning, immutable analysis plan revisions, organization analysis conventions, and the analysis choices register.

## Experiment planning and lifecycle

- **Single home experiment:** a run belongs to zero or one home experiment. Reference runs are compared without changing their home experiment or entering inferential fits.
- **Planned vs. recorded factor values:** planned factor values belong to the design unit; recorded factor values belong to the run binding and never inherit planned values when missing.
- **Execution bindings:** a planned unit holds zero or one active run binding; unbinding or moving runs preserves binding history. Assigning or moving the first run into a `planned` experiment transitions it to `active`.
- **Lifecycle transitions:** enforced by `EXPERIMENT_STATUS` (`backend/app/core/experiment_status.py`) and PostgreSQL triggers (`planned`, `active`, `completed`, `archived`). Milestone timestamps record the latest occurrence. Completing an experiment freezes a completion snapshot (design, runs, conclusion, available response cells, and Effects captures); editing a completed design requires reopening it first.
- **Owner directory:** lists workspace members eligible to own an experiment without email addresses, restricted to workspace scientists and admins.

### Committing a confirmation run

A scientist can save a prediction for one future unit before assigning
a run. This follows the [NIST guidance on confirmation runs](https://www.itl.nist.gov/div898/handbook/pri/section4/pri46.htm).
Reserving an empty validation unit creates no prediction.

#### Review the prediction

Use `GET /api/experiments/{experiment_id}/effects/prediction` with a
`response_id`, one `setting` entry per active factor (`UUID:value`) and the
execution `block` when named. Include factors omitted from the model.
The read returns the experiment ETag and a `confirmation` object with the
exact planned values, model, units and `review_digest`.

A null object means the prediction cannot be committed. The fit must supply a
one-unit interval in that exact block, even for a single named block.

The review digest covers the prediction's `runs_per_unit` range. When the model
uses group averages, show the fitted run counts alongside the warning that
the check binds one run. The scientist can still commit the prediction.

If a successful prediction cannot be committed, `confirmation_reason` identifies
a missing execution block, a factor unit change, unsupported decimal precision
or a level outside the current declaration. An unavailable prediction keeps
its own `reason`.

#### Commit the setting

Send `POST /api/experiments/{experiment_id}/effects/confirmations` with the
same `response_id`, `setting` array and `block`, the `review_digest`, a
positive design `position` and an optional `label`. Send the reviewed ETag
in `If-Match` and supply an `Idempotency-Key`.

The server repeats the named prediction from a single snapshot and checks
the digest of that snapshot and prediction. It checks the full input load
again under the revision capture locks. A stale ETag gives 412. Changed
inputs give 409 `inputs_changed` and a prediction that can no longer be
committed gives 409 `confirmation_unavailable` with the prediction or
commitment reason. Review a fresh prediction
before retrying.

A successful command returns the experiment receipt. Its record revision
identifies the new history entry. One transaction creates an unbound
independent validation unit, its planned factor values, the immutable
prediction and one audited experiment change. The database links the unit,
change, response specification and analysis plan revision within the same
experiment and workspace. A retry returns the original receipt.

#### Bind and check one run

Use the existing run binding command with the history entry's `unit_id`.
The unit accepts one fresh draft run created after commitment, without prior
bindings, observations or published responses. Moving a run follows the same
rule. Unassignment closes the check permanently. The planned values, block,
roles and replicate declarations stay fixed. Scientists can record deviations
and retire unbound units.

The design-units read includes `confirmation_status` on committed units.
Use `awaiting_run` to offer assignment of a fresh draft or a new upload.
A `bound` unit already has a run. A `closed` unit cannot be reused.

Retiring the response or changing its specification also closes an unbound
check. A bound run keeps its assignment and history explains the unavailable
comparison. Single uploads, split files and batch plans reject a closed
destination before accepting any rows.

Workspace viewers can read `GET /api/experiments/{experiment_id}/effects/confirmations`
in descending commit order with `offset` and `limit` (1–10). Each entry returns
the original named prediction, even if the experiment can no longer fit that
model. It includes the model version and selected terms, plan revision,
specification version and digest, Effects input digest, analysis scale,
convention, confidence level, support and interval endpoints in reporting units.
Support warnings still apply. Committing a setting does not certify any limits.

Use the original `prediction.runs_per_unit` range to describe the interval.
For pending and completed comparisons, flag a single run checked against a
fit that includes group averages. Earlier predictions omit the range.
Show one unit and mark its composition as unknown. Never infer the original
unit from the current model.

Show **Awaiting result** for `awaiting_result` while the unit has no run or the
bound run has no published response. For `compared`, the current numeric result
from that run and specification is `observed`. The `inside` flag includes both
endpoints of the original two-sided
[one-unit prediction interval](study-effects.md#response-surfaces-predictions-and-confirmation-runs)
(`m = 1`). The mean confidence interval and one-sided limit bounds answer
different questions.

For the same observation, `meets_original_limit` checks the response limits
saved in `original.limit`. The value must be at least `lower` and at most
`upper` where specified. Compare in reporting units even on the log scale.
The flag is null without a saved limit or a comparable observation.
The forecast's `original.limit.verdict` still uses strict prediction bounds.
For example, 26.468657 falls inside [26.279912, 33.285352] but misses a
minimum of 27, even if a later plan lowers the minimum to 26.

A retired unit, closed binding, archived run, changed response specification,
mismatched setting, stale or nonnumeric result, unresolved censoring or
nonpositive log response gives `unavailable` with a reason and no verdict.
A retired response has reason `response_retired` and a changed specification
has `response_changed`. An unresolved reporting limit has `censored_result`.

The original prediction retains the planned factor versions. Compare any
recorded values by factor identity, exact value, unit and dimensionless status.
A rename or added category alone leaves that comparison intact. Missing
recorded values remain missing.

The comparison uses the latest published result and returns its
`analysis_result_id`. A corrected result can change either verdict. The original
prediction and limits stay fixed when the model or plan changes.
Live Effects confirmation groups use the current model and group sizes. They
apply the same [censoring rule](study-effects.md#experimental-units-and-inputs)
and withhold a group that contains an unresolved result (`censored_result`).

## Organization analysis conventions

Each deployment stores immutable organization conventions in `analysis_convention_versions` (database triggers forbid updates and deletes; the highest version number is current). Version 1 defines a `0.95` confidence level (`α = 0.05` test level) and `0.80` target power.

## Analysis plans

An analysis plan stores an experiment's immutable, versioned analysis declarations, its canonical SHA-256 digest, and its pinned convention version.

### Pinning and revision history

- Creating an experiment leaves it unpinned. The first factor, planned unit, condition, response write, run binding/move, explicit start, or authored plan pins the current organization convention version.
- Duplicating an experiment starts a fresh analysis plan at revision 1 and remaps factor codings, strata, selected model factors and the interaction to new factor IDs. If any factor in either selection has retired, the copy keeps the model family and clears both selections. Responses and response-scoped declarations stay with the source experiment.
- Authoring a revision (`PUT /api/experiments/{experiment_id}/analysis-plan`) requires scientist access, `Idempotency-Key`, and the current experiment `If-Match` ETag. Omitting the convention version retains the current pin; specifying a version requires the current organization version. Identical writes are no-ops.
- **Timing and correction labels:** a revision saved while the experiment has any published response pointer is marked **revised after results were available** (recording per-response earliest publication times). For revisions touching only response-scoped declarations (`equivalence_targets` or `response_limits`), timing is evaluated per affected response. A scientist can also mark any revision as a **correction** with evidence.

### Comparison control

Each new revision records the control derived from the experiment design. The
server considers all active planned units marked as controls, including units
without a run. For each active factor, it saves the factor ID, its name at the
time of the revision, and the planned factor value shared by every control.
Numeric values use fixed decimal text without redundant fractional zeros.

Missing or conflicting values give that factor a null value. Other factors
keep their values. Recorded factor values never enter this decision.

The analysis plan read returns `control` on each revision. Its status is
`none` if there are no active controls, `identified` if every active factor
has a shared value, or `ambiguous` if any value is unresolved or there are
controls without factors. A null control means the revision predates control
history. Its original control stays unknown. The authored `document` and its
digest cover only declarations. Clients cannot submit a control on a plan.

A change in status, active control factor IDs or their shared values creates
one revision in the design command's transaction, with the same experiment
change and ETag. First use records the resulting control on revision 1.
New planned units created by binding or moving runs follow the same rule.
Renaming a factor or changing control membership without changing the
comparison creates no revision. Duplicating an experiment resolves the
control from the copied planned units and new factor IDs.

The new revision carries the convention pin, declarations and their original
response-specific timing. It records all published result evidence and
captures the previous Effects outcomes for active responses with results
using the same preparation and input checks as an authored revision.

For a control change, load all prior Effects inputs in one read snapshot.
Split an oversized input load into smaller response groups until it fits
or only one response remains. A cohort limit applies to the entire group.
After the snapshot closes, fit the responses together. If the output is too
large, fit each requested response with its limit dependencies from the
same inputs.

Verify each input group once under lock, including groups whose fits
exceeded capacity. A failed load must repeat with the same refusal.
A changed selection, load or digest aborts the entire edit with
`409 inputs_changed`. Retain each available outcome and record each
capacity refusal in that response's `results_evidence.effects_refusal`.
History shows the reason even when the design exceeds the model
suggestion limit.

A `/control` entry in `changed_fields` compares the two saved controls even
when the previous revision falls outside the requested page.

A workspace viewer can preview a design batch with
`POST /api/experiments/{experiment_id}/analysis-plan/control-preview`.
Send the same `units`, `factors` or `assignments` batch as the design edit.
The read returns `before`, `after`, `changed` and the experiment ETag for
the whole design. IDs for new factors are temporary until save. Check the
ETag against the design being edited and use that ETag for the write.
The preview neither saves the design nor validates unrelated design rules.

### Design adoption

Adopting a [reviewed run sheet](design-planner.md#adopt-a-reviewed-sheet)
adds one revision even when the declarations match the previous revision.
The revision uses the reviewed model family, all active factors and the
selected interaction pair, if present. It explicitly codes numeric axes as
`number` and the categorical factor of a mixed design as `categories`.
The [decision history](design-planner.md#read-prior-decisions) retains the
target and its directed label pair when specified. The revision carries the
convention pin, primary question, equivalence targets, response limits,
candidate constraints and the original timing of those declarations.
The control comes from the combined design.

Adopting a [sized sheet](design-sizing.md#review-and-adopt-a-qualifying-count)
uses the same revision rules. The sizing goal, pilot, residual SDs and loss
policy belong to the decision. An equivalence sizing margin does not create
a response-specific equivalence declaration.

Use the same capture batches and capacity refusals as a control change for
all active responses with published results. The new revision pins the
previous outcomes, including refusals, before the additional runs can affect
the fit. Read each through
`GET /api/experiments/{experiment_id}/effects/captures/{capture_id}`.
The capture identifies the previous revision. A later refusal in live
Effects leaves that evidence available.

Validate the combined levels before publishing. For example, a third
non-center level can invalidate a two-level numeric equivalence target.
That refusal rolls back the entire adoption.

### Declarations

- **Primary question:** `difference_from_control` or `best_condition` (flagged missing when an active control exists alongside an optimizing primary response, without blocking calculation).
- **`effects_model`:** `main_effects`, `two_factor_interactions`, or `full_quadratic` (omit/null to use the design suggestion).
- **`model_factor_ids`** lists the distinct active factors to model across responses. An empty or omitted list uses all active factors, including later additions. An explicit list fixes membership. The plan read lists active `model_factors` in design order, including those without planned levels.
- **`interaction_factor_ids`** selects one unordered pair for `two_factor_interactions`. The two factors must be distinct and in the model. All selected main effects remain. An empty or omitted list uses the full family for the chosen model.
- **Saving terms.** Selecting a subset or pair, or changing the family while keeping a selection, requires a nonblank reason. Removing both selections restores the family defaults. Invalid selections return `analysis_plan_model_factors_invalid`, missing reasons return `analysis_plan_model_reason_required`, and unknown, retired or foreign factors return `404`. A later retirement can withhold a fit with `model_factor_unavailable` until the plan changes.
- **History.** Immutable factor declarations and at most one pair per revision have composite foreign keys to the same experiment and workspace. UUID sorting makes reordering a no-op. Empty lists stay out of the canonical document, preserving earlier digests.
- **Choice provenance.** The `effects_model_terms` choice names the effective family, modeled factors and selected pair, with the author and revision where the selection began. Unselected families keep the original string choice.
- **`factor_codings`:** per-factor `number` (requires numeric factor with finite decimal levels and at least two distinct non-center active non-validation levels) or `categories`, stored in immutable child rows with same-workspace composite keys.
- **`factor_strata`:** per-factor `whole_plot` or `sub_plot` for [balanced split-plot analysis](study-effects.md#balanced-split-plot-analysis).
- **`equivalence_targets`:** directed `(response, factor, level, reference_level)` contrasts with finite bounds (`low < 0 < high` for raw scale; `0 < ratio_low < 1 < ratio_high` for log scale).
- **`response_limits`:** finite `lower` or `upper` bounds (or both, with `lower < upper`; positive on log scale) in response units, plus `constrain_candidates` (default `false`) to enforce limits during [optimum search](study-effects.md#response-surfaces-predictions-and-confirmation-runs).
- **Retired responses:** new or modified targets/limits require an active response (`analysis_plan_retired_response_declaration`); existing declarations on a retired response can be carried forward unchanged or removed.
- **Effects capture on change:** before saving a revision that changes the model, coding, strata, convention pin, targets, or limits, the command captures the prior Effects outcome for each affected active response with published results. Changing one response's limit also captures the candidates or constrained search refusals of other responses. Inputs are loaded in one snapshot, fitted outside the write transaction, and verified by full-load digest under locks. Drift during a direct revision gives `409 inputs_changed` with `Retry-After: 1`. [Design adoption](#design-adoption) requires a fresh preview after drift and omits that header.

## Analysis choices register

`GET /api/analysis-choices` exposes the code-owned register of every setting and fixed rule that affects a computed number or statistical claim (`backend/app/core/analysis_choices.py`).

- **Kinds:** `guarantee` (fixed invariant backed by named tests), `default` (versioned rule with fact names and pytest coverage; defaults never learn from past use), and `declaration` (user- or source-supplied fact).
- **Levels:** `organisation` (API spelling), `experiment`, `run`, `response`, and `view` (empty list for fixed code rules). Rules preceding results use only declared and recorded facts.
- **Choice records:** every published result, Effects read, and comparison carries `{key, value, origin, non_default}` where `origin` is `guarantee`, `default` (rule ID, version, facts), `convention`, `person` (actor, time, level), or `request` (live comparison selection).
- **Completeness guard:** unit tests verify that every opted-in specification/request model leaf belongs to a register entry or carries an explicit non-empty exclusion reason. Any new analysis threshold or setting must register an entry.
