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

The annotation table adds 37 constructed cases from the follow-up review,
including unknown scales, ambiguous sample and feed labels, gas fractions,
vessel tags, counter exports and translated labels. Some repeat earlier cases.
The original and annotation tables check exact outcomes. Review and holdout
inputs stay frozen. A code is an intended binding and `none` rules out a
binding. A wrong binding fails even when unit review would withhold the value.

## Results

| Cases | Intended bindings | Correct bindings | Asked | No match | Wrong bindings |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original, before this change | 372 | 372 | 32 | 295 | 0 |
| Original, final | 372 | 372 | 43 | 284 | 0 |
| Review, before this change | 333 | 299 | 52 | 227 | 0 |
| Review, final | 333 | 302 | 180 | 96 | 0 |
| Holdout, first pass | 65 | 62 | 8 | 30 | 0 |
| Holdout, before this change | 65 | 63 | 8 | 29 | 0 |
| Holdout, final | 65 | 62 | 30 | 8 | 0 |
| Annotation cases | 17 | 17 | 17 | 3 | 0 |

Every question is counted. An unknown annotation on an otherwise matching
label requires review of the column. Other columns continue importing. This includes deliberately
misleading labels such as `DO (controller)`. Eleven original labels changed
from no match to a question. The tests cap total questions at the observed
counts and still require at least 85% of intended bindings, with questions on
at most 10% of intended bindings.

The review table counts unitless pO₂ as an intended binding although the
pressure and saturation interpretations require review. The holdout was
first run before V1.PV in the review table led to recognizing V5.PV.
The feed rule now withholds F3_BTM because F3 could identify a feed.
The other two holdout misses use a hyphen within a reactor tag and a
Japanese reading qualifier.

## Expanded analyte catalogue

The [analyte table](analyte-headers.tsv) uses assay names, abbreviations
and unit placements from the following groups. It includes at least two
positive forms per new metric. The translations and combinations of names
and units are adapted examples. Only the analyser tags and the four
Controller headings come directly from exports or the lab trial.

- Cedex and FLEX use the [public exports](analysers/NOTICE) and
  [Roche assay details](https://custombiotech.roche.com/content/dam/acadia/productcatalog/189/407/Cedex%20Bio%20Test%20Details_Mar-2023.pdf).
  Ions also use the [species catalogue](../../app/db/seeds/species.csv),
  which gives each compound's source identifier and formula.
- Amino uses [Agilent amino acid standards](https://www.agilent.com/en/product/chemical-standards/biopharma/amino-acid-analysis-standards)
  and [Shimadzu HPLC applications](https://www.shimadzu.com/an/sites/shimadzu.com.an/files/pim/pim_document_file/applications/application_note/13186/l568_e.pdf#page=7).
- Acids and Sugars use [Shodex organic acid analysis](https://shodexhplc.com/knowledge-base/organic-acid-column-selection/)
  and [Thermo Fisher carbohydrate applications](https://tools.thermofisher.com/content/sfs/brochures/AI-71469-Chromatography-Foods-Beverages-Carbohydrates-AI71469-EN.pdf#page=26).
- Organics uses [Shimadzu headspace GC](https://www.ssi.shimadzu.com/sites/ssi.shimadzu.com/files/pim/pim_document_file/ssi/applications/application_note/14981/GC-2008-Simultaneous-Analysis-Compounds-Content-Beer-Headspace.pdf)
  and [hydrolysate analytes](https://doi.org/10.1186/s13068-018-1182-0).
- Language gives translated assay names. Short, Basis, Iron, Salt, Hydrate,
  Identity and Dimension test deliberately ambiguous or incompatible labels.

## Controller signals

The [controller table](controller-headers.tsv) includes the five Trial
headings `CSTR10.D (1/h)`, `CSTR10.Flow (L/h)`, `Viscosity (mPa.s)`,
`Torque (N.m)` and `pH.SP`. DAS and ambr use the controller exports above.
Power uses [stirred tank power and torque](https://www.eppendorf.com/de-en/lab-academy/applied-industries/bioprocessing/cell-culture-scale-up-using-stirred-tank-single-use-bioreactors/).
ViaMass uses the [BioPAT ViaMass instructions](https://www.sartorius.co.kr/wp-content/uploads/2021/01/Manual_BioPAT_ViaMass_SBI6015-e_211.pdf#page=68).
Vessel and the extra variants in each group combine controller terms with
common units and translations. Guard cases test incompatible roles,
unidentified equipment and ambiguous units.

## Catalogue comparison

The six tables use the same inputs and expected metric codes on both sides of the
catalogue update. The four original tables retain all 1,414 input cases. For the
new catalogue, previously unmatched channels with known identities now have a
target. For example, `pH.SP` is a pH setpoint. The annotation labels stay unchanged.

The first draft of the extra cases treated `Gln (mM)`, `Lac [mM]` and
`Lac (g/L)` as questions. These conflict with the accepted glutamine and
lactate labels in the earlier tables. The comparison keeps the earlier meaning
on both sides. The comparison checks that each previously bound header keeps its metric.
The analyte and controller tables use the same coverage rule as the review
and holdout tables. Each new metric must bind at least two cases. An expected
question can remain unbound. The counts distinguish those outcomes.

Language cases include German and Spanish translations. Organics and Acids
also include short forms for compounds whose names contain commas. The parser
treats commas as unit separators. Those full names may need manual review.
Identity includes bare numerical and stereochemical fragments that must stay
unbound.

| Headers after adding catalogue rows | Correct bindings | Asked | No match | Wrong bindings |
| --- | ---: | ---: | ---: | ---: |
| Original | 395 | 49 | 255 | 0 |
| Review | 326 | 184 | 68 | 0 |
| Holdout | 63 | 30 | 7 | 0 |
| Annotation | 17 | 17 | 3 | 0 |
| Analytes | 217 | 28 | 70 | 0 |
| Controllers | 111 | 30 | 23 | 0 |
| Total | 1,129 | 338 | 426 | 0 |

The first four sets gained 48 correct bindings, from 753 to 801. The 270
questions became 280, and unmatched cases fell from 391 to 333. A question
leaves the rest of the file available for import.
