# Experiment analysis plan

An analysis plan keeps an experiment's analysis declarations and a pin to one
[analysis convention version](analysis-conventions.md). Each immutable revision holds a
full document, its canonical SHA-256 digest and its convention version.
The revision counter starts at 1 independently of the experiment's other counters.

## First use and revisions

Creating an experiment leaves it unpinned. The first changed factor, planned
unit, condition or response write, run binding, run move or explicit start pins the current
convention version. A move pins each experiment whose membership changes. A duplicate
starts its own analysis plan at revision 1 with the source's current document, if any,
and the current convention version. It copies codings for the factors it duplicates and
uses their new factor IDs. The source keeps its history and pin.
Duplicates start without response definitions or response-scoped declarations.

An authored revision can be the first use. In that case the same command writes the
initial pin and the authored revision, both linked to the experiment change. A migration
pins version 1 for existing experiments with factors, units, conditions, response definitions,
or home runs. Those pins record `backfill` as the first-use operation and have system attribution.

`PUT /api/experiments/{experiment_id}/analysis-plan` takes the full document, an
optional convention version, and optional correction and reason fields. It requires
scientist access, an idempotency key, and the current experiment
ETag. A completed experiment can be edited after it is reopened. The supplied convention
version must be the current organization version. Omitting the version keeps the pin.
If the document and pin match, the command returns a receipt without adding a revision
or audit. Pinning requires an experiment change, so a no-op leaves an experiment with
no revision unpinned. Every authored revision advances the experiment's record and context
revision. The experiment change retains the before and after plan revision numbers,
convention versions and experiment-wide fields.

`GET /api/experiments/{experiment_id}/analysis-plan` returns the current revision or null,
the current organization convention version, missing declarations, `effects_model_suggestion`,
and `effects_factor_coding_suggestions`.
It also lists response labels, scales, output unit symbols from the latest response
specifications, and retirement status in `response_options`,
and factors with at least two planned non-center levels for declaring equivalence targets.
Its `revisions` page
uses `limit` and `offset` and is ordered by decreasing revision. Each revision carries the
changed fields as JSON Pointers with before and after values, its labels, evidence, reason,
author and time.

## Labels and declarations

A revision is **revised after results were available** when the experiment has a published response
result pointer. Under the experiment lock, the service counts those pointers and records
the earliest pointer publication time for each response. The count includes one pointer
per response and run with a published result. Replacing a pointer also replaces its
publication time.
A scientist can mark a revision as a **correction** by providing evidence. Both labels can
apply to the same revision.

The primary question is missing when an active control unit exists, the active primary
response maximizes or minimizes, and the analysis plan has no declaration. The choices
are `difference_from_control` and `best_condition`. A missing declaration never blocks a
calculation. Saving it uses the same after-results rule as any other edit.

`effects_model` applies to every response. It accepts `main_effects`,
`two_factor_interactions`, or `full_quadratic`. Omit the key or submit null to use the
model suggestion.
Setting, changing, or clearing the choice uses the after-results rule. The read reports
the suggested model and its design-based reason even when the document sets a choice.
The suggestion is null when there are no admitted units with a complete design to assess.
The [Effects contract](study-effects.md#the-model) defines the suggestion and fit refusals.

`factor_codings` applies to each named factor across all responses. The document lists
`{factor_id, coding}` entries in factor ID order. `number` requires a declared numeric
factor with finite decimal planned levels and at least two distinct non-centre levels
among active design units outside validation. `categories` is allowed for any factor.
A factor can occur once and must belong to the experiment and workspace. Omitting a
factor uses its design suggestion. The read supplies a suggestion for each active numeric
factor, or null when the Effects design cannot supply one.

The revision's factor coding rows are the source for that list. Composite keys tie each
row to the revision and factor in the same experiment and workspace. The rows are retained
with the revision and cannot be added after it is written. The canonical document assembled
for reads, history, and the digest omits an empty list.

`factor_strata` lists `{factor_id, stratum}` entries in factor ID order. Each factor
may declare `whole_plot` or `sub_plot` once, independently of its coding. The same
revision child row and scoped keys retain both declarations. An empty list is omitted.
Whole-plot labels belong to planned units and are edited through the design unit write.
Duplicating an experiment copies its unit labels and remaps the strata of copied factors.
See [balanced split plots](study-effects-models.md#balanced-split-plots).

`equivalence_targets` declares a directed contrast for one response. Each target names
the response, factor, level, and reference level. Both levels must differ and occur among
active, non-validation, non-center planned units. The factor must be coded as categories
or as numbers with two non-center levels. A raw response requires only finite difference
bounds `low < 0 < high`. A log response requires only finite ratio bounds
`0 < ratio_low < 1 < ratio_high`.

The revision retains one immutable child row per directed contrast, scoped by composite
keys to the revision, response and factor in the same experiment and workspace. The
response key also binds the margin form to its scale. The canonical document orders
targets by response, factor, level and reference level. It omits an empty list.

Changing only targets limits the revision's after-results evidence to responses whose
targets were added, changed or removed. A new or changed target records whether its
response had results at declaration. Later revisions that carry the same declaration
forward preserve that timing. Changes to the pin or experiment-wide declarations still
use the experiment-wide evidence rule.

`response_limits` declares finite `lower` and `upper` bounds in the response's
original units. A declaration requires at least one bound. When both are given,
`lower` must be less than `upper`. Bounds for a log-scale response must be positive.
Each response in the experiment and workspace can occur once. The canonical
document orders declarations by response ID and omits an empty list. Immutable
child rows bind each declaration to the revision and the response's scope and scale.
Set `constrain_candidates` to require the active response limits to pass during the
[confirmation search](study-effects.md#predictions-and-supported-region). It defaults to false.
Changes limited to response declarations record after-results evidence only for
responses whose targets or limits were added, changed, or removed. An authored limit
records whether its response had results at declaration. Carrying the same limit
forward preserves that timing.

New or changed response limits and equivalence targets require an active response.
After retirement, a declaration from the current revision can be carried forward
unchanged or removed. Adding or changing a declaration for a retired response returns
`analysis_plan_retired_response_declaration` with its response ID and the path to the
entry in canonical document order. The editor labels carried declarations as retired.

Before applying a revision that changes the Effects model, factor coding or stratum,
convention pin, equivalence target, or response limit, the command retains the old Effects outcome
for each affected active response with published results. Factor coding affects all
responses that use the experiment's design. A response limit affects its own response
and each response whose candidate evaluates that limit. An equivalence target affects
its own response. The history entry links each response to its
[Effects capture](study-planning.md#effects-captures).
Preparation takes a shared interactive preparation slot only when there are Effects
responses to capture. It loads their inputs in one scientific read snapshot and fits
after it closes, before the write command begins. The command reloads the inputs
under its locks and compares the digest of the whole load with the prepared digest.
Changed inputs return `409 inputs_changed` with `Retry-After: 1`. The command saves
no revision, capture or receipt, so the client can retry with the same key. A committed
key replays its receipt before preparation. Capture links commit with the new revision.

New experiment-wide fields can be optional document keys. Unset keys stay out of
canonical JSON so adding a field preserves existing document digests. Fields that
reference runs, responses, or levels belong in child tables keyed by analysis plan
revision, with composite foreign keys that enforce the same workspace.
