# Which readings can be used in calculations

## Reported readings

The single-run plot can show a source number in the source unit while its mapping or
unit is pending review. The export includes that number with its exclusion reason.
These readings never supply a canonical result, conversion, comparison, rate or balance.
Explicit withholding, incompatible units and failed gas checks still apply.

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

Display permission and approval are independent of file completeness. A source can
include both a reading that needs review and a cell the reader omitted altogether.
Keep the review reason on the reading. Keep the original cell and the reason the
reader skipped it in the import report. Confirming a metric does not fill a gap.
