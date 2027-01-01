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

Controller targets such as `pH.SP` and `Temperature SP` have their own metrics.
An exact lab metric name takes precedence over new assay and controller terms
when the reported unit is compatible. Competing lab names still require review.
Without a lab definition, a bare `Flow` tag does not specify a feed or a vessel flow.
A reactor prefix alone does not settle this. Redox in mV still needs confirmation because
that unit can also identify a raw signal.

As with lactate and acetate, acid and anion synonyms share one fixed species
basis. For example, citrate and citric acid use the mass of citrate(3−).
Check the reporting basis before comparing mass concentrations. Explicit
ammonium-ion labels use the ammonium species. Existing NH4+ molar headings
keep their ammonia metric. Total nitrogen and elemental reporting such as
`NO3-N` cannot be treated as nitrate mass. Salt and hydrate names need their
own mass basis. A name containing a comma can need manual mapping. For
example, use `23-BDO` for 2,3-butanediol.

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
