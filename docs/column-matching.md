# Matching imported time series

CSV headers, layout channels and ambr VariableKeys use the same matcher.
It compares complete active catalogue names, codes, synonyms and export
spellings after case, whitespace and subscript normalization. Numbered reactor
labels, loop tags and explicit reading markers such as PV can qualify a name.
Every additional bracket or comma field must identify a unit or a recognized
qualifier. A label such as `Temperature, jacket` stays separate from the
measured vessel temperature. Unknown annotations are kept for unit review.
Choosing a metric alone cannot turn an unrecognized unit into its default.
Similarity ranks suggestions only.

A bare leading number can denote a sample or time. An F-number before a
concentration, weight or volume can denote a feed. Both need review.
A trailing F-number or tank number stays part of the name. Only gas fractions
accept ppm, and values still need a catalogue conversion.

When multiple columns in a source match one metric, the importer keeps a
single reading that matched without removing a qualifier or number. If none
or several qualify, all need review. Each question offers that metric.
Confirmed mappings take precedence. Separate confirmed probes keep separate
acquisitions.

Name and unit must agree on the species, quantity and role. The unit can
distinguish pO₂ as dissolved oxygen saturation or partial pressure. Without
one the importer asks. A recognized mass or molar concentration can identify
the analyte even when converting its values still needs separate unit review.
Gas flow still requires a reference state.

Disputed columns remain unbound. Approved layout rules take precedence and
retain their catalogue and unit checks. In plain CSV review a confirmed
manual choice can be offered for the same header and reported unit in the
same workspace. The operator can also leave a column out. Specified-schema
corrections and assay analyte maps keep their separate review paths.

Changing header recognition leaves stored bindings and numbers unchanged.
The retained scientific resolver version governs calculated results and
does not select the header matcher. See the [header sources and scoring](../backend/tests/fixtures/instrument-headers.md).

## Calculation approvals

An approval binds a metric to its canonical unit, permitted source units and missing-unit
decision. New installations adopt a missing unit only for pH and OD600. A label that
does not resolve is never a missing unit. Only the reviewed fit, input basis and output
unit can produce a rate. See [installation and review](ops/scientific-readiness.md#first-install-and-upgrades).

The active plan checks each input against the reviewed metric definition, conversion
chains, ambiguous symbol claims, species and rate relationships. Balance target units
and same-sample titer partners also need approval. New units, unambiguous spellings,
descriptions and plausible ranges leave existing inputs approved. Older operator
registrations keep their missing-unit choice across metric-only edits when the live
default still matches. Review never rewrites older observations or repairs their evidence.

For a time series whose metric has no default unit, a confirmed mapping or a reviewed
channel rule can retain readings in the file’s own unit. The symbol in the file must
resolve to the selected unit and fit the metric’s quantity kind. The review applies
only to that column and its recorded conversion tree. It does not change the metric
catalog or convert values. An automatic match alone leaves the readings withheld.

A unit embedded in a long-table tag, such as `Sugar assay (g/L)`, stays with its
mapping through confirmation and reprocessing. If the metric has neither a
quantity kind nor a default unit, fermPlot cannot check compatibility. A platform
admin must set the quantity kind or a compatible default unit in **Data library →
Metrics**. Then reprocess the source in **Mappings**.
