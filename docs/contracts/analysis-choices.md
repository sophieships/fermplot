# Analysis choices

The analysis choice register lists settings that change a number fermPlot computes
or a claim it shows. It also lists fixed rules that protect the meaning of results.
Signed-in callers can read it at `GET /api/analysis-choices` without selecting a
workspace.

## Kinds and levels

Each entry has a stable key, a label, and one kind.

- A **guarantee** is a fixed rule that protects the meaning of a result.
- A **default** supplies a value or selects a method by a rule.
- A **declaration** supplies a fact fermPlot cannot determine from the run record.

The register names the levels where someone can set each choice today.
The levels are organization, experiment, run, response, and view. An empty list means
the code fixes the choice. The API spells the organization level `organisation`.

A choice precedes results when it has at least one settable level and none is view.
Each entry names what it affects. A choice can affect response results, the Effects
read, summaries, board figures, or display. The API serves display labels for kinds,
levels, effects, and fact names.

## Default rules and evidence

A default rule carries an ID, a version, a one-line reason for screens, its fact names,
and a pytest node ID that exercises the rule. Increase the version when the rule
changes. A declaration can carry a rule that supplies its initial value. A guarantee
names the backend or frontend tests that enforce it.

A rule uses the facts named in the register. A declared fact comes from a person or
source, such as an event source label. A recorded fact comes from the record, such as a
timestamp. An observed fact is a measured or computed value. A rule for a choice that
precedes results can use declared and recorded facts. Defaults never learn from past
use.

`event_kind_from_label:v1` supplies the initial kind of a run event. A person can
declare a different kind. The response window choice reads the recorded kind.
A window may name a catalog kind or bind a specific event and its expected kind.

`withdrawal_kind_default:v1` supplies `analytical_sample` when a sample states no kind.
`sample_order_default:v1` supplies `reading_before_sample` when the run's volume
readings lack a common source profile declaration.
`sample_share_warning:v1` sets the analytical draw warning threshold at 5% until
conventions v2 carries it.

`off_gas_oxygen_drop:v1` sets the minimum oxygen drop for RQ to 0.05 percentage points.
`off_gas_mass_basis_tolerance:v1` sets the reported RQ check's relative tolerance to 1%.
The run declares its gas source and can declare a fixed volume basis. See
[Off-gas rates](run-data.md#off-gas-rates).

## Choice records

A choice record carries a register `key`, its effective JSON `value`, an `origin`,
and a `non_default` flag. The register supplies the display label for the key. The
origin has one of four kinds.

| Kind | What it records |
| --- | --- |
| `guarantee` | A fixed rule, including use of source values as recorded |
| `default` | The rule ID, rule version, and the available facts as name and value pairs |
| `convention` | The pinned organization convention version |
| `person` | The actor, principal ID, time, and level of the choice |

The `non_default` flag marks a choice that overrides its default rule. The Effects read
attributes the log scale to the change that created the response. It attributes the
authored model to the analysis plan revision that set it. With the model unset,
`effects_terms_suggested_from_design` version 4 uses the design units and the declared
`primary_response_objective` to suggest the model. The fact is null when no active
response is primary.
The scientist can override it at the experiment level. The analysis plan read exposes the
suggestion with its design-based reason. The scientist can set `effects_factor_coding`
for individual factors at the experiment level. Records for this key map factor names
to their effective coding and group factors by origin. Authored codings cite the author
and `analysis_plan_revision` that set each coding. The unset factors cite
`numeric_coding_from_design` version 1.
The rule uses the declared `factor_kinds` and the planned design. It assigns numeric
coding to a declared numeric factor with exactly two non-center levels. For other
declared numeric factors, incomplete crossings permit numeric coding only if the
design cannot support the requested or suggested categorical model. Design declarations can come from
several changes or a backfill. They join the choice records when
[per-result choice tracking](https://github.com/sophieships/fermplot/issues/414) records
their origins.

The `effects_lack_of_fit` choice cites `pure_error_from_repeated_design_points`
version 1. The rule uses the residual from block and design-point means as pure
error for the lack-of-fit and curvature tests. The choice cites the available
design levels, replicate membership, and fitted residuals.

A response spec version records the choices made in its scientific specification.
An edit preserves the origins of unchanged choices. The result's input manifest adds
resolved facts, such as acquisition eligibility and the kind of a selected event,
to those records. It includes the guarantees that apply to the method and input,
the available run facts, and the pinned convention for the rate interval. The
scalar consumes recorded quality and time coordinates. Import time-zone defaults
and quality-rule settings affect their upstream production.

A result records a person's run declaration from its stored evidence or audit event.
For a source-supplied value with no person or default rule, the guarantee records
that fermPlot used the recorded value as supplied. Default facts include the
evidence available at the time of writing. For earlier response spec versions, the
immutable change supplies the author when fermPlot writes the next result.
Previously retained results keep their original evidence.

Compare records an explicit selection as a live `request` origin. Its default
origins use the same rule ID, version, and facts as a choice record.
`growth_anchor_inoculation` version 1 reads declared metric kinds from the catalog
and anchors relative growth comparisons on inoculation to preserve growth lag.
`compare_event_occurrence_label` version 1 selects the first occurrence by default
and names it in the chart label when the kind repeats. The comparison read includes
the effective kind and occurrence beside their origins.

## Coverage

Guard tests collect named pytest nodes, locate named Vitest cases, and check the facts
used by rules for choices that precede results. The field guard checks every opted-in
model's leaf classifications. It includes each union variant in its field paths, even when
the variant has only a discriminator. Each leaf belongs to one register entry or carries
a field annotation with a nonempty reason for exclusion.
The API test checks that the read exposes entries and display labels. Test references
and field paths stay in Python for the guards.

A new threshold or analysis setting needs a register entry. When reviewing a change,
check fixed thresholds in code as well as settings in request and specification
models.
