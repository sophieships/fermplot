# Instrument header checks

The TSV columns are source group, header(s), separate unit cell and
expected metric code, `ask`, or `none`. A comma belongs to the
header cell. A pipe separates literal variants. Only the first uses the separate
unit cell, if supplied. Numbered vessels count as distinct headers. The test exercises time-series matching against the shipped metric
catalogue with the canonical unit plans. A metric means the identity is right.
Unit conversion and admission to calculations remain separate checks.
An unanswered question has candidates and no metric. A non-match has neither.

## Public headers

These are selected column names or result labels. For stacked workbook headers
the strings are the reader's flattened names. The first nine groups also have
file provenance in [the intake manifest](../../scripts/intake_public_set.jsonl).

- BLU, FLEX, Cedex and NC use [Allotropy parser examples](https://github.com/Benchling-Open-Source/allotropy/tree/99692476c6c8048bddc6ea7ab88d631ca3affd6d/tests/parsers)
  for Vi-CELL BLU, BioProfile FLEX2, Cedex HiRes and NucleoView (files 01, 04, 06, 07).
- Chi uses [ChiBioFlow](https://github.com/nahanoo/ChiBioFlow/tree/64378f2e) (09).
- Labfors uses [cultivation MIMO](https://doi.org/10.17632/b3h4m69jd7.1) (15).
- DAS uses [CORA additional file 3](https://doi.org/10.34810/data1807) (20).
- ambr uses [Tamminen culture sheets](https://doi.org/10.5281/zenodo.5846028) (21).
- XY uses [fed-batch xylitol, YP](https://doi.org/10.5281/zenodo.10671450) (10).
- W68 uses [wort fermentations](https://doi.org/10.5281/zenodo.19690248), EXP001 and EXP016.
- CHO uses [parallel CHO reactors](https://doi.org/10.5281/zenodo.20829178), EXP001.

## Adapted headers

These groups exercise lab spellings, translations, abbreviations and alternative
unit placements. They are constructed variants, including deliberately wrong
units and qualifiers in the conflict group, not additional instrument exports.

- BioFlo uses the [BioFlo DO calibration guide](https://www.eppendorf.com/product-media/doc/en/234698/Fermentors-Bioreactors_Protocol_040_BioFlo-120_BioFlo-320_A-Guide-Calibration-BioFlo-120-BioFlo-320-Dissolved-Oxygen-Sensors.pdf),
  [Hach kit manual, p. 9](https://cdn.hach.com/7FYZVWYB/at/vcnn9qjs6tv63fxfqtwr9g6k/Stream_Survey_Test_Kit_Manual_for_Kit_2712000.pdf#page=9)
  and [Horiba D-210PD/D-220PD, p. 37](https://static.horiba.com/fileadmin/Horiba/Products/Water/Download/Instruction_Manual/GZ0000618247_IM_J_D-210PD_D-220PD.pdf#page=37).
- Countess uses the [Countess 3 FL guide, pp. 29–31](https://documents.thermofisher.com/TFS-Assets/LSG/manuals/MAN0019567-Countess-3FL-Automated-Cell-Counter-UG.pdf#page=29)
  and BLU above. A count label alone lacks a volume basis.
- culture combines the CHO, ambr, Labfors and FLEX labels with the unit plans.
- conflict pairs labels and units from those groups, W68 and DAS. Probe A and
  Probe B have deliberately opaque names to test suggestions by unit alone.

## Additional checks

The review table adds 578 distinct header and separate-unit pairs. These are
constructed examples covering common instruments, translations, vessel tags,
units, other quantities and controller or statistical roles. It includes the
407 supplied problem cases and the 171 other cases from the same two runs.
The holdout table contains 100 new cases written with their expected outcomes
after implementing the matcher and before running it on those cases.

For these two tables a metric code identifies the intended binding. `none`
means no metric is safe. A question counts against the question budget in
either case. An incorrect binding fails immediately. The checks require
at least 85% of intended metric bindings and at most 10% questions.
The original table additionally checks the exact question and non-match
outcomes. A wrong binding counts even if unit review would withhold it.

## Results

| Cases | Intended bindings | Correct bindings | Asked | Wrong bindings | No match |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | 372 | 372 | 32 | 0 | 295 |
| Review | 333 | 299 | 52 | 0 | 227 |
| Holdout, first pass | 65 | 62 | 8 | 0 | 30 |
| Holdout, final | 65 | 63 | 8 | 0 | 29 |

The original table now expects a question for unitless PO₂ and recognizes
ammonium on a molar basis. Controller and statistical qualifiers without a
matching metric, and unknown labels with only a rate unit, stay unassigned.
The review denominator includes unitless pO₂, where a question is deliberate.
The review case V1.PV led to a fix that also recognized V5.PV in the holdout.
The two other missed holdout labels use a hyphen inside the reactor tag and
a Japanese reading qualifier.
