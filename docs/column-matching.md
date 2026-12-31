# Matching imported time series

CSV headers, layout channels and ambr VariableKeys use the same matcher.
It compares complete active catalogue names, codes, synonyms and export
spellings after case, whitespace and subscript normalization. Numbered reactor
labels, loop tags and explicit reading markers such as PV can qualify a name.
Every additional bracket or comma field must identify a unit or a recognized
qualifier. A label such as `Temperature, jacket` stays separate from the
measured vessel temperature. Similarity ranks suggestions only.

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
