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
unique eligible/type policy. An explicit selector with no binding for the current
run returns its binding-missing reason. A resolved identity that contradicts an
explicit binding is a caller error, detected before reading observations. Resolved
phase intervals retain the phase ID. Discovery and physical alignment belong to
input resolution; the pure evaluator does not infer them.

## Input and unit boundary

`RunEvaluationInput` accepts one resolved acquisition and full-resolution
`Observation` values already expressed in the spec's output unit. Every observation
must name that acquisition. All five methods accept measurements or assays and any
approved dimension or approved dimensionless identity whose values can be expressed
in the requested output unit. Their shared registry `output_unit_rule` requires
that declared unit identity to match the spec, or returns a supplied incompatible
unit outcome. It does not establish catalogue approval or perform conversion.

The input resolver must select the metric, source, assay method and native series;
prove unit/basis and time-frame compatibility; convert through the shared exact-ratio
path, including offsets; and avoid duplicate origins or assay projections. It must
resolve acquisition eligibility before numeric availability. It must never feed
chart-retained points to a scalar calculation. These database and catalogue duties,
and retained input manifests, are outside the delivered pure evaluator.

## Methods

Every method requires at least one eligible observation. Windows are all, inclusive
finite interval, resolved closed phase, or resolved event. Event windows are valid
only for `event_value:v1`. Time comparisons use the supplied binary64 coordinates
as exact rationals; no interpolation, resampling or display rounding is applied.

| Method | Rule |
| --- | --- |
| `min:v1`, `max:v1` | Finite extremum; equal extrema retain the scalar, full tie count and at most eight origin IDs. |
| `sample_mean:v1` | Arithmetic observation mean, with exact rational accumulation and one final binary64 rounding; not time-weighted or a replicate mean. |
| `last:v1` | Maximum native time. Multiple observations at that time are ambiguous even when their values agree. An otherwise eligible untimed all-window observation makes the result incompatible. |
| `event_value:v1` | Exact requires equality and defaults tolerance to zero. Prior selects the latest time at or before the event; next selects the earliest at or after it; nearest minimizes absolute distance. Non-exact tolerance is finite, positive and inclusive. Only ties at the winning instant/distance are ambiguous. |

NULL/NaN values are missing markers. A selected infinity returns incompatible.
Time coordinates must be finite; observations and resolved times reject booleans.
Untimed observations cannot enter interval/phase/event windows; all-window extrema
and mean can use untimed observations. Text/censoring interpretation is not a method.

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

Each result carries method/evaluator versions and an `implementation_digest`: SHA-256
of the evaluator source bytes, a NUL separator and the specification source bytes,
computed when the module loads. It identifies those two source implementations, not
the deployment, runtime dependencies, catalogue or observation content. Future
manifests must retain those additional identities separately.

Reducers consume an iterable once without retaining all observations. Origin samples
are bounded; exact accumulators grow with numeric magnitude and count, not a list of
rows. Database query/chunk limits, resource certification, manifests, publication and
human scientific sign-off remain separate acceptance work. No legacy analysis API
is adapted or certified by this implementation.

## Explicit dimensionless identity amendment (2026-09-05)

The output identity is the required `unit_id` plus `dimensionless`, a strict boolean
whose default is false. A UUID names a catalogue unit and requires false; a null unit
requires explicitly true. Missing unit IDs, null alone, contradictory pairs and
coerced boolean values fail validation. Effective specs retain both fields.

`RunEvaluationInput` carries the matching `values_unit_id` and
`values_dimensionless` pair. All five methods compare the complete input/output
identity before reading observations. A contradictory identity is a caller error;
an unresolved unit remains an incompatible outcome even when the requested output
is dimensionless. No reducer or conversion arithmetic changes.

The input resolver must separately prove explicit dimensionless approval for the
selected metric/version and admission of the actual observation provenance. It passes
those canonical values directly without calling unit conversion. A null or unknown
unit is never evidence of dimensionlessness. This pure contract does not broaden
database assay/measurement eligibility or establish catalogue approval.

The independent dimensionless fixture uses values 1.25, 2.5 and 3.75 at native times
0, 1 and 2. The five methods produce min 1.25, max 3.75, sample mean 2.5, last 3.75
and exact event value 2.5 at time 1, with recorded origins and complete accounting.

## Physical window frame amendment (2026-09-05)

A phase or event that cannot be mapped into the selected acquisition's native frame
returns the incompatible reason `native_time_frame_incompatible`. This is distinct
from an absent/untimed event or an open phase. A source-relative clock is not aligned
to an absolute event merely because they belong to the same Run. Interval windows
continue to use native coordinates. The resolver must retain the actual alignment
proof it consumes; upload time never supplies an anchor. This extends only the closed
unresolved-window reason set and changes no calculation arithmetic.
