# Scientific scalar specifications

**Status:** Pure scalar specification and evaluation, 2026-09-05. Preliminary scientist review is
pending; this document does not certify a pilot calculation or enable publication.

## Effective specification

`ScientificSpecV1` in `backend/app/schemas/scientific_specs.py` is the closed scalar
specification. Unknown fields and method parameters fail. Its JSON dump includes
every effective default. Version is the integer `1`; numeric bounds and tolerances
accept finite JSON numbers, including integers, and reject booleans and strings.

A spec selects one metric and one source kind (`measurements` or `assay_results`),
one acquisition per run, a window, quality, calculation and output unit. An assay
method filter applies only to assays. There is no automatic source union or
acquisition pooling. Responses select good observations, optionally adding suspect;
bad observations cannot be selected. Missing results are never replaced by zero.

Acquisition, phase and event selectors use explicit unique per-run bindings or a
unique selection policy. An explicit selector with no binding for the current
run returns its binding-missing reason. A resolved identity that contradicts an
explicit binding is a caller error, detected before reading observations. Resolved
phase intervals retain the phase ID and event spans retain both event IDs. Discovery and physical alignment belong to
input resolution; the pure evaluator does not infer them.

## Input and unit boundary

`RunEvaluationInput` accepts one resolved acquisition and full-resolution
`Observation` values already expressed in the spec's output unit. Every observation
must name that acquisition. All six methods accept measurements or assays and any
approved dimension or approved dimensionless identity whose values can be expressed
in the requested output unit (the input basis for `rate:v1`). Their shared registry
`output_unit_rule` requires that declared unit identity to match the spec, or returns a
supplied incompatible unit outcome. It does not establish catalogue approval or perform
conversion.

The input resolver must select the metric, source, assay method and native series;
prove unit/basis and time-frame compatibility; convert through the shared exact-ratio
path, including offsets; and avoid duplicate origins or assay projections. It must
resolve acquisition eligibility before numeric availability. It must never feed
chart-retained points to a scalar calculation. These database and catalogue duties,
and retained input manifests, are outside the delivered pure evaluator.

## Methods

Every method requires at least one eligible observation. Windows are all, inclusive
finite interval, resolved closed phase, resolved closed event span, or resolved event
instant. Event instants are valid only for `event_value:v1`. Time comparisons use the supplied binary64 coordinates
as exact rationals; no interpolation, resampling or display rounding is applied.

| Method | Rule |
| --- | --- |
| `min:v1`, `max:v1` | Finite extremum; equal extrema retain the scalar, full tie count and at most eight origin IDs. |
| `sample_mean:v1` | Arithmetic observation mean, with exact rational accumulation and one final binary64 rounding; not time-weighted or a replicate mean. |
| `last:v1` | Maximum native time. Multiple observations at that time are ambiguous even when their values agree. An otherwise eligible untimed all-window observation makes the result incompatible. |
| `event_value:v1` | Exact requires equality and defaults tolerance to zero. Prior selects the latest time at or before the event; next selects the earliest at or after it; nearest minimizes absolute distance. Non-exact tolerance is finite, positive and inclusive. Only ties at the winning instant/distance are ambiguous. |
| `rate:v1` | Least-squares slope over native hours, from at least three observations ("Windowed rates and separate input basis" below). |

NULL/NaN values are missing markers. A selected infinity returns incompatible.
Time coordinates must be finite; observations and resolved times reject booleans.
Untimed observations cannot enter time-bounded windows. All-window extrema
and mean can use untimed observations. Text/censoring interpretation is not a method.
The stored response resolver withholds a censored assay result (`metric-identity.md`) as the
resolver exclusion `result_censored`, after acquisition selection and only when no
other resolver reason applies, so a censored result never decides which acquisition is
selected and never reaches a method. `resolver_exclusions.result_censored` accounts
for these rows across the extracted input. Scalar assay evidence `censoring_bounds` counts only those
that pass the response's quality and time selection, including event direction and
tolerance. It stores `left_count`, `largest_left_limit`, `right_count`, and
`smallest_right_limit` in previews, retained manifests, and matrix cells. Limits use
the same conversion from the canonical assay value to the evaluator's basis as
measured values. A direction's limit is null when its count is zero or any of its
selected limits cannot be converted. Earlier manifests lack these bounds. Effects
uses them to decide when a [measured extremum is exact](study-effects.md#the-experiment-read).

Results distinguish `value`, `missing`, `incompatible` and `ambiguous`; only value
outcomes carry a scalar. Counts have mutually exclusive precedence: quality excluded,
missing value, untimed, outside window, non-finite, included. They count observations,
not runs or replicates. Source exclusions preceding evaluation require separate
resolver accounting. Event results retain candidate time, event time and distance;
for an ambiguous tie, the sampled candidate is not a uniquely selected observation.

## Registry and evidence

`METHOD_REGISTRY` in `backend/app/services/scientific_methods.py` supplies real
parameter-model references that validate and normalize defaults, accepted source
kinds, minimum observation count, time/empty/tie rules, the output-unit validator,
reducer and runnable independent-fixture pytest references. GF-07, GF-08 and GF-11
fixtures have manual or rational expected results independent of reducer calls.

Each result carries method/evaluator versions and an `implementation_digest`, the
version digest of `EVALUATOR_VERSION` ("Hand-bumped implementation versions" below). It
identifies the evaluator version, not the deployment, runtime dependencies, catalogue or
observation content. Future manifests must retain those additional identities separately.

Reducers consume an iterable once. Origin samples are bounded; exact accumulators grow
with numeric magnitude and count, not a list of rows. Only `rate:v1` retains
observations: its included (time, value) pairs, 16 bytes each. Database query/chunk limits, resource certification, manifests, publication and
human scientific sign-off remain separate acceptance work. No legacy analysis API
is adapted or certified by this implementation.

## Explicit dimensionless identity amendment (2026-09-05)

The output identity is the required `unit_id` plus `dimensionless`, a strict boolean
whose default is false. A UUID names a catalogue unit and requires false; a null unit
requires explicitly true. Missing unit IDs, null alone, contradictory pairs and
coerced boolean values fail validation. Effective specs retain both fields.

`RunEvaluationInput` carries the matching `values_unit_id` and
`values_dimensionless` pair. All six methods compare the complete input/output
identity before reading observations. A contradictory identity is a caller error;
an unresolved unit remains an incompatible outcome even when the requested output
is dimensionless. No reducer or conversion arithmetic changes.

The input resolver must separately prove explicit dimensionless approval for the
selected metric/version and admission of the actual observation provenance. It passes
those canonical values directly without calling unit conversion. A null or unknown
unit is never evidence of dimensionlessness. This pure contract does not broaden
database assay/measurement eligibility or establish catalogue approval.

The independent dimensionless fixture uses values 1.25, 2.5 and 3.75 at native times
0, 1 and 2. The five methods other than `rate:v1`, which needs a catalogue result unit,
produce min 1.25, max 3.75, sample mean 2.5, last 3.75
and exact event value 2.5 at time 1, with recorded origins and complete accounting.

## Physical window frame amendment (2026-09-05)

A phase or event that cannot be mapped into the selected acquisition's native frame
returns the incompatible reason `native_time_frame_incompatible`. This is distinct
from an absent/untimed event or an open phase. A source-relative clock is not aligned
to an absolute event merely because they belong to the same Run. Interval windows
continue to use native coordinates. The resolver must retain the actual alignment
proof it consumes; upload time never supplies an anchor. The closed
unresolved-window reason set and the calculation arithmetic are the same for every
frame.

A `source_relative` acquisition maps a phase or event only through a declared clock
alignment on its data source (`docs/contracts/source-interpretation.md`, "Declared
clock alignment"). Without one, every phase and event window over that acquisition is
`native_time_frame_incompatible`. With one:

| Window | Run origin | Outcome |
| --- | --- | --- |
| Phase stated in elapsed hours only | `declared`, `derived` or none | Resolved at the phase's hours |
| Phase or event stated as an absolute instant | `declared` | Resolved at the instant minus the origin |
| Phase or event stated as an absolute instant | `derived` or none | `native_time_frame_incompatible` |

A phase edge that takes its instant from an event counts as stated as an instant. A
phase edge that carries both an instant and hours still refuses when the two disagree.
Observations are evaluated at the source's own hours in every resolved case. A
`derived` origin moves when an earlier timestamped file arrives, so it never places an
instant on an aligned clock.

The window evidence carries `clock_alignment` beside `run_origin_ts_utc` and
`run_origin_kind` whenever the acquisition's source is aligned, resolved or refused:
the alignment's `id`, `data_source_id`, `kind`, `principal_id`, `actor_name` and
`declared_at`. An unaligned refusal carries no `clock_alignment` key.

### Event spans

An `event_span` takes two event selectors, `start` and `end`. Each resolves on the
run's clock under the same rules as an event instant. A missing, ambiguous, incompatible
or untimed boundary gives its event reason for that run. An end before the start gives
`event_span_reversed` with outcome `incompatible`. Equal times form a closed interval at
one instant. The retained window records both boundary proofs. Every method that accepts
a phase accepts this interval, with both endpoints included.

## Windowed rates and separate input basis (2026-09-19)

`rate:v1` is ordinary least squares with an intercept over full-resolution native-hour
observations. Its closed parameters are `fit: linear|log_linear` (default `linear`) and
required `input_basis: {unit_id, dimensionless}`, with the existing explicit identity
rule. `spec.output` is the distinct actual catalogue result unit, never a concentration
masquerading as a slope. Inverse hours also requires a UUID and `dimensionless=false`.
Other methods retain their existing identity and serialization rules.

The shared resolver converts evidenced canonical values to the input basis, never to
the rate output. Linear slopes are differences in that exact numerator per one hour;
affine input offsets change the intercept, not slope. Log-linear fits use natural logs
of numeric values in an explicitly reviewed ratio-scale basis. Source, canonical and
basis chains must have positive factors at every step and zero composed offsets.
The reviewed fit tuple asserts ratio-scale meaning; neither root status nor symbols
establish it. Invalid common canonical/basis context is refused before consumption.
An individual unsuitable source is counted as `log_unit_incompatible` in the earlier
resolver partition, before acquisition selection. Other approved safe sources remain
eligible; unused affine source approvals do not invalidate the whole plan. No safe
source retains the existing explicit acquisition non-value outcome.

Rate permits all, inclusive interval, resolved closed-phase and event-span windows. Event instants
remain exclusive to `event_value:v1`. At least three observations and two distinct
finite native times are required; repeated timestamps are independent equal-weight
observations. There is no resampling, averaging duplicate times, smoothing, interpolation,
quality weighting, replicate pooling or maximum-growth-window search.

Rate bucket precedence is quality_excluded, missing_value (null/NaN), untimed,
outside_window, non_finite, nonpositive (log only), included. Untimed rows are excluded
even in all windows. Selected infinity poisons the result, but an outside infinity is
outside_window. Log zero/negative values are excluded, never logged or counted missing.
After complete accounting and existing context precedence, selected infinity yields
incompatible/non_finite_value; n<3 yields missing/insufficient_rate_observations;
a single distinct time yields incompatible/degenerate_rate_time. Unrepresentable slopes
yield incompatible/non_finite_value. Non-value outcomes publish no scalar.

The one-pass reducer keeps a fixed number of exact-rational accumulators and the included
(time, value) pairs as binary64, which the residual autocorrelation below needs.
For supplied binary64 x and y (binary64 `math.log(y)` for log fits), it computes
Sxx=sum(x²)-sum(x)²/n, Sxy=sum(xy)-sum(x)sum(y)/n, Syy=sum(y²)-sum(y)²/n.
Slope=Sxy/Sxx, rounded once to binary64. No epsilon decides degeneracy.
R²=Sxy²/(Sxx*Syy) for Syy>0; exact arithmetic bounds it to [0,1]. Constant response
has slope zero and undefined R² with reason `constant_response`.

A value outcome reports how well its slope is known. With RSS=Syy-Sxy²/Sxx, the residual
sum of squares (in log space for a log fit), the standard error of the slope is
sqrt(RSS/(n-2)/Sxx) with n-2 degrees of freedom. The radicand is exact; its root is the
integer square root at no fewer than 128 significant bits, rounded once to binary64. RSS
of exactly zero gives a standard error of zero. A standard error that binary64 cannot
represent yields incompatible/non_finite_value, as an unrepresentable slope does.

The residual autocorrelation is r=sum(e_i*e_(i+1))/sum(e_i²) over the residuals in
native-time order, computed exactly and rounded once; it is null when RSS is zero.
Observations arrive in origin order, so the reducer orders the retained pairs by time
itself, and observations at one time by ascending value (log value for a log fit): the
evidence is a function of the observation set, not of arrival order. Least squares assumes
independent residuals, so the standard error is withheld when r > 2/sqrt(n), decided on
the exact rationals. The gate is one-sided: negative autocorrelation does not withhold.
The slope, r and the degrees of freedom are still reported.

The 95% interval is slope ± t(0.975, n-2) × standard error. It is not retained:
`rate_interval` (`schemas/rate_interval.py`) derives `{interval_low, interval_high}` when
a result is read, both null when the standard error is withheld, so a numeric library's
Student t quantile never enters evidence that replay and the regression baselines
compare bit for bit. Prepared cells, response history entries and released previews
carry it as `rate_interval` beside the retained scalar.

The interval covers the scatter of the observations about the fit and nothing else. It
does not cover calibration, the form of the model or the choice of window. With few
points serial correlation cannot be detected (no residual vector exceeds the bound for
n ≤ 5), so the interval of a short series rests on independence that was not checked.

Closed fit evidence is `{n,r_squared,r_squared_reason,actual_start_hours,actual_end_hours,
standard_error,degrees_of_freedom,residual_autocorrelation,standard_error_reason}`.
n equals included; bounds are the included min/max and are null for n=0. Unavailable
fits retain consumed n/bounds and null R² with `fit_unavailable`; successful nonconstant
fits have finite R² and null reason. `standard_error_reason` is set exactly when the
standard error is null: `autocorrelated_residuals` for a gated value outcome, and
`fit_unavailable`, with null degrees of freedom and autocorrelation, for every non-value
outcome. Results of evaluator version 1 retain only the first five fields and have no
interval. Requested/resolved bounds remain in the separate retained window. Preview,
durable execution and retained replay use this same reducer.

## Hand-bumped implementation versions (2026-10-14)

The evaluator `implementation_digest` is the SHA-256 of `evaluator:<EVALUATOR_VERSION>`
(`services/scientific_methods.py`), and the resolver implementation digest is the SHA-256
of `resolver:<RESOLVER_VERSION>` (`services/retained_execution.py`). Neither reads source
files or installed dependency versions, so a comment edit or a dependency upgrade keeps
stored results fresh and queued jobs runnable. A version is bumped by hand when
evaluation or input-resolution semantics change; a changed scientific-regression
baseline is the signal, and `make ci-scientific-versions` fails a pull request that
changes a v1 response an existing baseline records without moving either version.
Evaluator version 3 uses the [exact correction for listed withdrawals](reactor-balance.md#quantities)
in the growth fit.
Resolver version 9 requires [current gas-flow binding evidence](scientific-unit-evidence.md#gas-flow-2026-11-27).
Resolver version 11 records [analysis choices](analysis-choices.md#choice-records)
in the retained manifest context for each published response result. The bump
marks earlier results stale for `resolver_changed`. System recompute republishes
them with the new evidence, and earlier manifests continue to read without choices.
Resolver version 12 records directional censoring bounds for scalar responses and
marks earlier scalar results stale for `resolver_changed`.
An evaluator bump also widens the accepted `evaluator_version`
in `schemas/retained_inputs.py` and `frontend/src/lib/validation/prepared-study.schema.ts`.
Withholding a censored assay result as `result_censored` carries no bump: every row
stored before `assay_results.censoring` existed is uncensored, so no stored input
resolves differently and no regression baseline moves.

Stored digests are opaque identities. Rows recorded before this amendment hold
source-file digests, are not rewritten, and compare unequal to the version digests, so
those results read as stale once and refresh through the existing path. Any digest unequal
to the running one marks a result stale and refuses a queued job with
`implementation_changed`, as before.

## Response result input digests

For balance results the catalogue digest covers the specification and run-fact metrics
and their unit conversion trees, the units used in solution recipes and additions, the
recipe species and their ingredients, the closure species, and the output unit. The
approval digest covers the consumed approvals keyed by input name. Freshness checks
resolve the scope from the stored specification and the run's current declarations.

Each published scalar stores two SHA-256 digests. The catalogue digest covers the
metric row and the conversion trees rooted at its approved canonical, approved source
and output units. A rate result also includes its output's rate relation and the tree
of its numerator, when present. The digest includes aliases on those trees and other
symbols or aliases with the same normalized lookup keys, with the colliding units'
base chains. It includes the metric's species and reported-as species, the parts they
give and their definitions, following the parts recursively. The digest uses every
column of the selected rows, ordered by primary key, with UTC timestamps and canonical
JSON.

The approval digest covers that metric's canonical and source unit ids, absent-unit
rule, rationale and conversion fixtures. A rate result also includes the exact fit and
basis approval for its output and the reviewed numerator pin. Source ids and fixtures
are ordered before hashing. Reviewer, review time and approvals for other results do
not enter the digest.

The result reads as `catalogue_changed` when the same catalogue scope gives a different
digest and as `plan_changed` when the active plan gives a different approval digest or
omits the approval. The catalogue epoch fences publication and keys cached comparisons.
The full plan identity still fences response admission and publication. Titer
conversions from cell content or mass fraction use the catalogue epoch in their
catalogue digest, covering their reference units and any partner metric.

## Event windows

`unique_event_kind:v1` matches the run's recorded `event_kind` exactly. The selector
names a code in the global `event_kinds` catalog. Zero matches give `missing` with
`event_missing`. More than one match gives `ambiguous` with `event_repeated`. A single
match with no timestamp gives `incompatible` with `event_untimed`. The window uses the
kind recorded on the event, including any reclassification.

Each new `explicit_per_run:v1` event binding records `run_id`, `event_id` and the
expected `event_kind`. Authoring checks the kind against the bound event. If that event's
kind later differs, resolution returns `missing` with `event_kind_mismatch`. Existing
bindings stored without a kind still resolve by event ID.

Phase windows match `phase_type` exactly.

## Titer

A titer response declares `input.titer_basis`. The metric's quantity kind must
match the basis. Existing specifications without a basis keep their original
observation and unit rules.

| Basis | Input | Reported titer |
| --- | --- | --- |
| `concentration` | Product mass per litre of broth | Mass concentration |
| `cell_content` | Grams of product per gram of dry cells | Cell content × dry cell weight in g/L |
| `mass_fraction` | Product wt% in broth | wt% × broth density in kg/L × 10, in g/L |
| `active_titer` | Activity per volume, such as U/mL | Activity concentration |

Cell content takes the reviewed `dry_cell_weight` assay from the same sample.
Mass fraction takes the reviewed `broth_density` assay from the same sample or
uses the positive constant `input.density_kg_per_l` declared in the spec. Partner
assays follow the response's quality selection and must have a finite numeric
value. If an eligible sample in the response window has no usable partner, the
result gives `titer_partner_missing` and names the sample. Several eligible partners
give `titer_partner_ambiguous`. Activity and mass use disjoint unit conversion trees.

Retained observations record the partner values in g/L or kg/L and the identity
of each partner assay used. The result records the basis and up to eight partner
records for the selected observations. For a sample mean the result samples the
partner evidence, and the retained observations carry the complete record.

### Harvest titer

Organization convention [D9](https://github.com/sophieships/fermplot/issues/337) defines
harvest titer as the last eligible product concentration at or before harvest. The server
serves the `harvest_titer` authoring template and event tolerances in `GET /api/analysis-choices`.
The template uses `event_value:v1` with `prior`, the single `final_harvest` event, and
`event_value_tolerance_by_source:v1`. The template requires `input.metric_id` to reference
a metric with analysis role `product` and a quantity kind listed under [Titer](#titer).
A response created with `quantity: harvest_titer`
keeps its quantity and declared `input.titer_basis` on edit. The server refuses departures
from the template with `response_quantity_mismatch`, a reason and a pointer to the field.
Existing responses without a declared quantity keep their stored specifications. The demo
harvest responses use the same sampling rule. D9 also calls for a sample matrix of supernatant
or broth, which responses do not record yet. Assay selection uses the sample's draw time.
D9 allows up to 4 hours for product assays and 1 hour for product readings, including the boundary.
An absent harvest gives `event_missing`. If eligible observations exist but none fall
within the window, the result gives `no_candidate_within_tolerance`. A continuous run
returns `harvest_continuous_run`. “Product, last reading” uses `last:v1` across the run.

The rule `event_value_tolerance_by_source` v1 sets the draft to 4 hours for assay
results, 10 minutes for DO, pH and temperature time series, or 1 hour for other
time series. The spec stores the effective tolerance. A default carries the
`event_value_tolerance_by_source:v1` rule and the choice record names the source
and metric. For an unnamed response, editing the tolerance removes the rule from the
spec and credits the person in the choice record. Exact matching retains its
zero-tolerance rule.

## Balance quantities on several inputs (2026-11-16)

`ScientificSpecV2` (`schemas/balance_specs.py`) specifies a quantity of an open reactor
read from several inputs (`contracts/reactor-balance.md`). `ScientificSpecV1` and every
stored spec keep their meaning. The response definition PUT accepts either version,
using `schema_version` to select the format. The definition GET returns the effective
specification and the pinned metric for each input key.

A version 2 spec dumps no key for an optional field left at its default: `species`,
`absent_gases` and `gas` on a spec that declares none, and `sort` on a measured entry.
Each later optional field follows the same rule, and a new method arrives
as a new member of the `calculation` union. A spec stored before either change then dumps
the same JSON after it, which response history, the stored-spec triggers and response edits
compare with the stored spec.

The version is the integer `2` and has no default. `inputs` is a closed map from role to
the `SpecInput` above: metric, source kind, acquisition selection and assay method. A
method reads its own roles; a missing required role, or a role the method does not
read, fails validation. The calculation determines the result unit, so the spec has no `output`.
Only `closure:v1` also reads a species list ("Closures" below).

Stored balance definitions take volume from the run and refuse `inputs.volume` with `422` and item code `volume_from_run`.
`GET /api/balance-methods` lists the authorable methods, their output units and bases,
and their required and optional metric roles. Role options give the quantity kind, any
fixed or paired species, and the role an optical density input can replace. The route
also lists the kinds for element closure entries.
The method supplies the output symbol and any basis to the definition and its results.
Net formation pins the catalog unit for g. A balance rate pins the catalog row for its
symbol when available and can be stored without that row. A dimensionless balance has
no catalog unit.

| Method | Required roles | Optional roles | Result |
| --- | --- | --- | --- |
| `net_formation:v1` | `concentration` | `sampled_volume`, `delivered` | g |
| `volumetric_productivity:v1` | `concentration` | `sampled_volume`, `delivered` | g/(L·h) |
| `yield:v1` | `formed_concentration` (or `formed_optical_density`), `consumed_concentration` | `sampled_volume`, `formed_optical_density`, `formed_delivered`, `consumed_delivered` | g/g |
| `growth_rate_on_amounts:v1` | `concentration` | `sampled_volume` | 1/h |
| `specific_rate:v1` | `species`, `biomass` | `sampled_volume`, `delivered` | g/(g·h), pg/cell/day, or pmol/cell/day |
| `mean_specific_rate:v1` | `species`, `biomass` | `sampled_volume`, `delivered` | g/(g·h), pg/cell/day, or pmol/cell/day |
| `viable_cell_integrals:v1` | `biomass` | None | cells·day (IVCC) and cells·day/L (IVCD) |
| `closure:v1` | None | `sampled_volume` | mol/mol |
| `mass_closure:v1` | None | `sampled_volume`, `oxygen_uptake`, `carbon_dioxide_release` | g/g |

Mass closure follows the total-mass balance in Doran,
[*Bioprocess Engineering Principles*, 2nd ed., section 6.1](https://www.educate.elsevier.com/book/details/9780122208515).
The run supplies an independent mass basis, solution deliveries, evaporation, and
harvests. See [Mass closure](reactor-closure.md#mass) for the ledger and refusals.

A role names its metric; nothing is chosen by name or sort order. `balance_role_problems`
(`schemas/balance_roles.py`) checks the catalog facts its caller passes in. Each role's metric
has the role's quantity kind (`cumulative_volume_withdrawn` for `sampled_volume`,
`concentration` for a concentration role, `cumulative_amount_delivered`
for a delivered role, `optical_density` for `formed_optical_density`). A species'
concentration and delivered metrics carry one species code. The formed optical density
metric also names that species when either formed role is present. A yield's formed and
consumed species differ. The role check returns each input problem and is empty when
every role fits.

Each role's basis is fixed by its kind: g/L for a concentration, g for a delivered or
removed mass, L for sampled volume, and the metric's canonical unit for optical density.
The resolver converts to that basis as it does to
`input_basis`; a metric that cannot convert is `output_unit_incompatible`. A metric held
in a molar unit fits only when its species has a formula, and the caller converts it to
grams with `mass_from_amount` (`core/composition.py`). The role check names a molar
metric whose species has no formula.

The window is `all`, `interval`, `phase` or `event_span`, as for `rate:v1`.
`selection.quality` applies to every input. All balance methods require
`max_bracket_gap_hours`, a finite non-negative
number with no default: the widest online segment, two consecutive readings of one
input, that a value or an integral may interpolate across. See the
[balance clock rules](reactor-balance-clocks.md#reading-times).

`evaluate_balance_spec` in `app.services.balance.evaluator` evaluates the registered balance methods.
It takes one `RunEvaluationInput` per key from `spec_inputs`, the metric and species
identities, the run facts and their admitted channels. `BALANCE_METHODS` selects the
evaluator and supplies the result's implementation version and digest. Retained
preparation and replay use `evaluate_balance_run` to admit the run channels and resolve
run gas evidence before calling the spec evaluator.

`read_run_facts` reads declarations and `apply_run_facts` builds the reactor record from
those facts and the admitted channels. The run supplies the working volume, withdrawals,
deliveries, initial charges, sample order and calibrations. A `sampled_volume` role
supplies analytical withdrawals when present. The vessel step is shared by all balance
methods.

`response_implementation_digests` uses the method digest from `BALANCE_METHODS`
and the balance resolver digest for balance freshness. An earlier method digest reports
`method_changed`. An earlier balance resolver digest reports `resolver_changed`.
Balance resolver version 3 resolves the mass closure's run volume, density, evaporation,
and solution channels, and retains each in-run addition's amount. Mass closure uses
implementation version 3. For a v2 regression response with the
same source data and specification, a change to the resolved inputs requires an increase
to `BALANCE_RESOLVER_VERSION` in `services/balance/retained/resolve.py`. A change to the result
requires an increase to that method's version in `services/balance/evaluator/methods.py`.
The API publishes balance methods and reasons in `MethodName` and `ReasonCode`. The
inputs arrive on the run's clock: deciding that they share one (same source, an origin or
a declared alignment) belongs to the resolver that produces them, and the evaluator checks
no source or origin.

### Volumetric productivity

`volumetric_productivity:v1` uses the product species named by the authored concentration
metric. It pins the catalog unit `g/L/h` and displays g/(L·h). Its parameters include the
required `variant` and the common `max_bracket_gap_hours`. `whole_cycle` requires finite,
nonnegative `turnaround_hours`, including zero. The other variants refuse that parameter.

`final_pre_harvest`, `culture_average`, and `whole_cycle` require an `all` window.
`production_phase` requires an `event_span`. The start of the resolved span sets
the starting amount and time. The final harvest sets the closing time for every
variant. The response editor uses the final harvest as the end selector when it
creates the span. Product classes and their default production start events are
not yet defined.

`calculation.product_matrix` defaults to `broth`. For `supernatant`, declare a liquid
fraction in (0, 1] on the run's working volume source. The result retains the sample
share, the turnaround label when applicable, and the selected event identity for
production phase. The input snapshot pins the resolved harvest for replay. The
[reactor balance contract](reactor-balance.md#volumetric-productivity) gives the
volume-time conventions, refusals, and batch, fed-batch, and opening-amount reference cases.

### Stored balance results

`RetainedBalanceResult` has `schema_version: 2` and lives in `AnalysisResult.scalar_outputs`.
The matrix, saved response tables, JSON export, and history carry it in their existing
`scalar` field. CSV exports carry the balance evidence in `balance_result` when the
selection includes a balance result. Scalar results keep their existing format.

The result records its run, method and implementation digest, outcome, reason, and
output identity. The dimensionless unit `1` carries the basis `g/g` for yield or
mass closure and `mol/mol` for element closure. `value` is a point value. A
`bounded` result carries `bounds` with its endpoints and censored assays, and
`display_value` when the rounded endpoints agree. The matrix shows the endpoints.
Summaries, numeric filters and KPIs use current point values.

The stored result retains the evaluator's evidence, including the observation buckets
for run-fact channels and any sample order assumption. The matrix checks the recorded
buckets against the manifest's selected counts after resolver exclusions.
Inputs listed in `unread_inputs` have empty buckets. A refusal before input admission
can omit buckets for inputs it never read.

Balance history reads the named inputs from manifest schema 2. Readers check the
result against the pinned run, specification and implementation. Freshness also
uses the run revision, catalog epoch, plan registration and resolver implementation
that produced the result.

### Observation accounting

Every input reports the evaluator's buckets in the evaluator's order. For each input
read, the buckets add up to the observations it was given. Every role needs a native time.
The caller can supply left-censored substrate assays for
[bounded results](reactor-balance.md#substrate-below-the-reporting-limit).
Concentration and optical density use the requested window. For `net_formation:v1`,
the lower bound is the run's inoculation and the supplied window sets the upper bound.
The metric identifies the species. The run facts supply inoculation and zero declarations,
and record whether the species is a substrate. Only admitted assay-result observations can
establish a measured opening, and their origin IDs supply the evidence. An online role
(sampled volume or delivered mass) also keeps the latest reading at or before the window's
start and the earliest at or after its end for interpolation at the window's edges. Every
other reading outside the window is `outside_window`.
`growth_rate_on_amounts:v1` counts concentrations that are not positive as `nonpositive`,
as `rate:v1` does. An input whose unit, acquisition or window did not resolve refuses the
result with its reason and role, and no input's observations are read.

`balance_repeat_mean:v1` reduces admitted quantitative assay readings that carry
sample identity to one value per time for one input and acquisition. The
[retained balance resolver](retained-scientific-inputs.md#balance-input-manifests-2026-12-07)
supplies that identity. Readings without sample identity that share a time give
`repeated_time`. For readings with sample identity, the evaluator averages injections
in an aliquot, aliquot means within a sample, and sample means at the same time, giving
equal weight at each level. A missing aliquot label groups the unlabeled injections of
that sample. The means use exact rational arithmetic on the decimal readings and round
to a float at the end. Corrections replace the reading in its history. A coincident
admitted censored reading or a repeated online reading also gives `repeated_time`.

The result keeps the pooled value, sample codes, and each source reading with its ID,
aliquot, and injection. `pooled_groups` counts the times with a pooled value and
`pooled_readings` counts their source readings once. The input buckets still count raw
readings. If a pooled value supplies the opening, its opening evidence references the
first reading ID in lexical order and the pool gives the full list.

At each level, spread is (maximum − minimum) divided by the absolute value of the
mean at that level. Identical readings have zero spread. A nonzero range at a zero
mean has no finite relative spread, so it is treated as above the threshold. A spread
above a supplied acceptance limit gives `repeats_disagree` with the input, time,
level, and readings. Without a supplied limit, a spread above 10% reports the same
evidence as an advisory and the mean remains available. The stored disagreement
records the threshold and the spread. A spread above the finite number range is stored as
an exact fraction. A spread equal to the threshold is accepted.

FDA describes when a test method may average replicate injections or repeat
preparations of one sample and calls for withholding a result when replicate
variability exceeds the method's limit. It also cautions that averaging can conceal
variation. [*Investigating Out-of-Specification (OOS) Test Results for Pharmaceutical
Production*, Revision 1 (May 2022), sections IV.C.1 and V.B.2](https://www.fda.gov/media/158416/download).

Level-by-level weighting, relative spread, and the 10% advisory are fermPlot
conventions. Averaging distinct samples at one time into one value is also a fermPlot
convention, and each sample contributes its own withdrawal volume. [Decision #72](https://github.com/sophieships/fermplot/issues/72)

A non-finite reading in any input is `non_finite_value` with its role. A balance refusal
(`contracts/reactor-balance.md`) is a no-result reason of the same name, with the role and
time that decided it; `bracket_too_wide` carries the segment's bounds
(`segment_start_hours`, `segment_end_hours`) in place of a time:

| Outcome | Reasons |
| --- | --- |
| `missing` | `no_volume_channel`, `no_online_bracket`, `bracket_too_wide`, `insufficient_observations`, `no_shared_interval`, `inoculation_event_missing`, `opening_amount_missing`, `non_positive_amount`, `no_offline_bracket`, `gas_basis_unresolved`, `partial_coverage`, `calibration_missing` |
| `incompatible` | `non_positive_consumption`, `non_positive_volume`, `decreasing_counter`, `gassed_level`, `out_of_range`, `non_positive_outlet_inert`, `non_positive_input`, `bottle_reversal`, `repeats_disagree` |
| `ambiguous` | `repeated_time`, `delivered_twice` |

Refusal evidence names the input that decided it. `delivered_twice` names both the spec input
and the run solution supplying the species. `bottle_reversal` names the solution and elapsed
hour of the reversal. The result lists each delivered species that no role names in
`ignored_delivered_species`. An
`inoculation_event_missing` result reports the run, species and recorded inoculation
event count. An `opening_amount_missing` result names the run and species. Formation evidence
includes the opening measurement, declaration or rule described in
[Reactor balance](reactor-balance.md#opening-amount-for-run-formation).

`growth_rate_on_amounts:v1` fits the [corrected log amounts](reactor-balance.md#quantities)
with `rate:v1`'s exact least squares and reports the same fit evidence: R², the slope's
standard error and degrees of freedom,
and the residual autocorrelation check that withholds the standard error. Its 95% interval
is derived on read (`slope_interval` in `schemas/rate_interval.py`) and covers only the
scatter of the corrected log amounts about the fit (`interval_covers`), not volume or
assay error. Net formation, yield and both specific rate methods report no interval and say why
(`interval_withheld`: `not_propagated_through_balance`); propagation through the balance
is a later step of #2066.

The two specific rate methods require `direction`, either `formation` or `consumption`.
They use concentration metrics for `species` and `biomass` and the numerator species'
delivered mass for `delivered`. A biomass concentration in a cells-per-volume unit
gives pg/cell/day or pmol/cell/day, according to the numerator species.
The same count concentration can supply growth on amounts or both viable-cell integrals.
See the [specific rates balance](reactor-balance.md#specific-rates) for the shared
observation span, exposure and fit.

### Biomass from optical density (2026-12-02)

A yield's formed species or a closure species entry can name dry weight, optical density
or both. When both are named, the evaluator reads dry weight if its acquisition resolved
or carries any reason other than `acquisition_none_eligible`. It reads optical density
when no dry weight acquisition is eligible. The skipped input has empty observation
buckets and contributes neither context nor readings.

For each optical density input it reads, the evaluator looks up the run's
[calibration](run-calibrations.md) by metric ID before checking input context. A missing
calibration gives `outcome=missing`, `reason=calibration_missing` and the optical density
input key as `role`. The evaluator classifies the readings in the optical density metric's
canonical unit, then multiplies each included value by `g_per_l_per_unit`. The result is
grams of dry weight per liter of broth and is used as the species' concentration. No
liquid fraction applies.

`calibrations` in the result holds each calibration used, including its ID and factor,
keyed by its optical density input. Observation buckets and any refusal that identifies
the calibrated concentration use that same key.

### Closures

`closure:v1` closes one element over the run (`contracts/reactor-closure.md`). Its
parameters are `max_bracket_gap_hours` and the required `element`: `carbon`, `nitrogen`
or `electrons`. The result is the amount of the element the cells formed over the
amount they consumed, the net-conversion basis of `contracts/reactor-closure.md`.

`species` lists the species the closure weighs. An entry can name `concentration`,
`optical_density`, `delivered` and `removed`. An entry with a concentration or optical
density is measured and declares no sort. An unmeasured entry declares `flow_only` or
`unassayed`. Validation enforces these requirements. The spec states
no species code and no formula. An entry's species is the one its metrics name, and its
formula comes from the catalogue. Another method with a species list fails validation,
and so does a closure with none.

`absent_gases` lists `oxygen` or `carbon_dioxide`, each once. A gas declared absent counts
as zero. A gas that the gas form does not give, that is not an entry and that is not
declared absent is a missing term: carbon needs carbon dioxide's removed input, and
electrons need oxygen's delivered input. A nitrogen closure needs no gas.

For each entry, `balance_role_problems` also takes the catalogue's species facts: formula
and whether the cells use it. It checks that:

- each input's metric has the input's kind: `concentration`, `optical_density`,
  `cumulative_amount_delivered` or `cumulative_amount_removed`;
- the entry's metrics name one species, and that species has a formula;
- no species is listed twice, and none is a gas the spec declares absent or the gas form
  gives;
- carbon dioxide has no delivered input, because its removed term is net of the inlet,
  and an unmeasured carbon dioxide entry must be `flow_only`.

An entry's problem is keyed `species.<index>`, counting from 0, and an input's problem
`species.<index>.<input>`.

Closures read every concentration per liter of broth and record that basis for each
species. Closures do not read the run's liquid fraction.

`evaluate_balance_spec` checks the closure's catalog facts before admitting its inputs.
A spec whose metrics do not fit is a caller defect. An entry's concentration and optical
density keep the requested window. Its delivered and removed inputs are online. An
unassayed entry's delivered counter also includes pre-window observations so the balance
can check the history that establishes opening inventory.

A zero-weight species supplies observation buckets for each resolved acquisition. Its
unresolved context or non-finite readings do not refuse the closure, except for a gas
term required for coverage. Explicit binding contradictions still raise, even when a
unit is unresolved. Inputs, including zero-weight species, must share the resolved
window instance when a phase or event span is selected. The alternate biomass input described above
is skipped before these checks. The arithmetic is `element_closure`'s.

A closure that lacks a term its element needs is `missing` with `partial_coverage`.
`missing_terms` names each required term it lacks, including the `liquid_outflow` of a
declared continuous or perfusion run. A complete closure with insufficient
consumption is `missing` with `too_little_consumed_to_judge`. Both results keep the
closure evidence and its signed unaccounted amount. The evidence includes the species
terms, their concentration bases, the oxygen term, and the volume and withdrawal sources.
A closure reports no interval (`interval_withheld`: `not_propagated_through_balance`).

### Gas form

`gas` (`schemas/gas_specs.py`) declares one of the three forms of `contracts/reactor-gas.md`
and the metrics for it. A closure spec describes a rig and its analyzer.
The [run gas declaration](run-data.md#off-gas-rates) uses the same composition
form for a single run. A closure spec with a gas form has no entry for oxygen
or carbon dioxide and declares no gas absent.

Every declaration is required and has no default. An optional measurement is a metric or
`null`, never left out. A spec that leaves a declaration out fails validation, and the
error names the stream: `outlet`, the inlet line's name, `oxygen_uptake` or
`carbon_dioxide_release`.

- `composition`: `lines`, each inlet line by name, and `outlet`. A line declares its flow
  metric, the basis (`dry` or `wet`) of its flow and of its fractions, its oxygen and
  carbon dioxide fractions, its inert fraction and its water fraction. The outlet declares
  the basis of its fractions, its oxygen and carbon dioxide fractions, a measured outlet
  flow with its basis, its inert gas (`nitrogen` or `argon`) with its fraction, and its
  water fraction. A line declares an inert fraction exactly when the outlet does.
- `rates`: for each of `oxygen_uptake` and `carbon_dioxide_release`, the rate metric, its
  sign (`as_named` or `reversed`) and the volume it was divided by: a volume metric, a
  constant, or `null` for a rate of the whole vessel.
- `totals`: for each, the total metric and its sign.

A flow is always a metric. An inlet fraction and a rate's volume can be a declared
constant (`{"constant": 0.2095}`). Each declared mole fraction must be in `[0, 1]`,
and the sum of declared constants on an inlet line must be at most 1. Whether a line's
flow is a setpoint comes from its metric's kind.

`balance_role_problems` keys each gas input's problem `gas.<path>`, as
`gas.lines.air.flow`, `gas.outlet.water` or `gas.oxygen_uptake.divided_by`. It checks
that:

- a line's flow binds only `inlet_gas_flow` or `inlet_gas_flow_setpoint`, and a measured
  outlet flow only `outlet_gas_flow`, never `analyser_sample_flow`. Each flow metric
  must have canonical unit `mol/h`. A unit problem identifies the flow argument and
  gives the canonical unit found and the unit required;
- each fraction binds `inlet_gas_fraction` or `outlet_gas_fraction` and names its gas:
  `oxygen`, `carbon_dioxide`, `water`, or the inert gas's species (`dinitrogen` or
  `argon`);
- a rate binds the per-litre kind when it declares a volume and the whole-vessel kind
  when it does not, and names its gas; a rate's volume binds `volume`;
- a total binds `cumulative_net_gas_exchange` and names its gas;
- oxygen and carbon dioxide have a formula in the catalogue, keyed `gas`.

Each gas input's [calculation unit](reactor-gas.md#inputs) is fixed by its kind.
Authoring reports a unit problem at the input's path when the catalog cannot convert
the metric's canonical unit to that calculation unit. Inlet and outlet mole fractions
accept an explicit dimensionless identity. Every gas input is online. The evaluator
builds the totals (`balance.evaluator.gas_totals`) and puts
them in the record as oxygen delivered and carbon dioxide removed, both flow-only. A
closure's `gas` holds those totals with their form, outlet-flow method and setpoint lines.

For composition and rates, the evaluator finds the first and last shared liquid assays
for the closure's participating species within the selected window, before calculating
ledger totals. The intersection of that assay interval with the common bounds of all gas
series the form uses defines the domain for the gap cap, endpoint coverage and divisor
volume. Both liquid endpoints need gas coverage. Only original gas segments with positive
overlap can trigger the cap. Each score uses the merged gas knots and the endpoints of
its own interval, so an interior liquid assay adds a through-run prefix and leaves the
terminal score unchanged.

A nitrogen closure accounts for gas observations and checks their context for caller
errors. Unresolved gas context and non-finite gas readings do not refuse nitrogen, which
builds no gas totals. A carbon or electron closure whose gas form is refused has that
refusal's code. An `out_of_range` refusal for an oxygen, carbon dioxide or inert fraction
outside `[0, 1]` names the fraction's role and the knot's time. If the fractions the
method reads on an inlet line sum to more than 1, `out_of_range` names the line
(`gas.lines.<name>`) and the knot's time. Other gas ledger refusals give the role `gas`.
Declared water and inert inputs supply buckets for resolved acquisitions. Water readings
can refuse the closure when basis conversion or a wet remainder uses them. Measured
outlet flow makes all inert readings unused, so their unresolved context or invalid
readings do not refuse the closure.
