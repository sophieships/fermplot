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
names the pytest nodes that enforce it.

A rule uses the facts named in the register. A declared fact comes from a person or
source, such as an event source label. A recorded fact comes from the record, such as a
timestamp. An observed fact is a measured or computed value. A rule for a choice that
precedes results can use declared and recorded facts. Defaults never learn from past
use.

## Coverage

Guard tests collect the named pytest nodes and check the facts used by rules for
choices that precede results. The field guard walks scientific scalar specs, response
definitions, Compare requests, series queries, KPI specs, run event and operation
mode requests, and parsed run-summary columns.
It includes each union variant in its field paths, even when the variant has only
a discriminator. Each path belongs to one choice or has a reason for exclusion.
The API test checks that the read exposes entries and display labels. Test references
and field paths stay in Python for the guards.

A new threshold or analysis setting needs a register entry. When reviewing a change,
check fixed thresholds in code as well as settings in request and specification
models.
