# Species seed build for #2508 pull request B, 2026-11-27

How the checked single-structure compounds became rows of `backend/app/db/seeds/species.csv`.
The input is the research seed list `species-seed/` from the 2026-11-26 closure follow-up
research, kept outside the repository (`seed.csv`, `corrected.csv`, `not_yet.csv`, `README.md`).
The build script and its report sit beside it in `species-seed-b/`; the raw PubChem, Wikidata and
CIAAW responses stay in `species-seed/raw/`. Nothing was fetched for this build.

Built on branch `feat/2508-species-seed-compounds` from pull request A's head, `01d5c49a6`, on Sophie's laptop (macOS,
Python 3.13), and rebuilt on 2026-11-27 with the name cleanup below.

## The research checks

The research run (`species-seed/README.md`, "Checks, in order") rejected a row when any of these failed:

1. The PubChem record exists and its InChIKey, formula and charge equal the catalogue's.
2. Molar mass: PubChem's MW equals the catalogue's, and the CIAAW mass of the formula is within 0.05 g/mol plus half
   the last printed digit.
3. A second source (Wikidata P235 to P274, or the catalogue's own) gives the same formula.
4. The names the row was meant to carry agree with the record's names.
5. Class checks: stated elements present, water count equals the name's, no hydrate under a water-free name, ions only
   where the row is an ion, amino acids carry N, no neutral metal atom next to an acid.
6. The formula is the sum of the SMILES fragments.
7. The catalogue's parts match the record's fragments.
8. Computed C and N mass fractions agree with the catalogue's within 0.0005.

`work/checks.csv` holds 690 rows: 672 pass, 18 reject.

## Counts

All from `python3 -I build.py species-seed input/species_a.csv out/species.csv out/report.json`
(`report.json`, `counts`), except the last line.

| Step | Rows |
|---|---:|
| `seed.csv` | 672 |
| `corrected.csv` rows that join (boric acid, molybdenum trioxide, sodium hexametaphosphate, tin(II) chloride dihydrate, HEPES sodium salt, spectinomycin dihydrochloride pentahydrate, monensin sodium) | 7 |
| Candidates | 679 |
| Already seeded by pull request A (same InChIKey, CID or code; A's row and code kept) | 49 |
| Merged into another candidate as one reagent | 7 |
| Left for pull request C | 129 |
| Added | 494 |
| Rows in `species.csv` (A's 53 plus the added) | 547 |

Of the 494 added rows, the parts rule gave: 273 with no parts (269 whose only part was the row itself, 4 with none:
2 named none and 2 are the mixes below), 101 whose one 1-mole part had no row and named the same compound, and 120
whose parts are seeded rows that balance in every element and charge (`report.json`, `rules`).

A variant that gives an acid or base no parts when its one part is its own seeded ion
(`build.py ... acids_own`) leaves 90 rows for C and adds 533. It was not used: the decided rule leaves an unbalanced
row out.

## Hand decisions

One reagent, two records (the kept row takes the dropped row's names):

| Kept | Merged into it | Why |
|---|---|---|
| `hygromycin_b` (56928061) | `hygromycin_b_35766` | stereo records of one product |
| `nystatin` (6433272) | `nystatin_a1` (11286230) | stereo records of one product |
| `geneticin_sulfate` (16760463) | `g418_disulfate_geneticin_sulfate` (16218858) | stereo records of one product; the pair then goes to C (sulfuric acid is not seeded) |
| `alpha_lipoic_acid` (864) | `lipoic_acid` (6112) | the reagent is sold racemic; 6112 is the R form |
| `calcium_d_pantothenate` (443753) | `beta_alanine_..._calcium_salt_2_1` (8714) | same salt; goes to C (`d_pantothenate` not seeded) |
| `cellobiose` (439178) | `d_cellobiose_cnp0226604_15` (10712) | same sugar |
| `dithiothreitol` (439196) | `d_1_4_dithiothreitol` (446094) | the reagent is racemic DTT |
| A's `glucose` | `2r_3s_4r_5r_2_3_4_5_6_pentahydroxyhexanal` | aldehydo-glucose record whose names are all glucose |

The other 41 InChIKey first-block groups are different compounds and keep every row: an acid and its ion, D, L and
DL forms, anomers (`alpha_d_glucose` and `glucose`, `alpha_lactose` and `lactose`, `maltose` and `beta_maltose`),
isomeric sugars and polyols, `iron_iii_edta` and `monoferric_edetate`.

No formula (a mix of related compounds, #2508 decision 1b-0b): `nourseothricin_sulfate` (by name), `nystatin`
(`not_yet.csv` lists Nystatin as a mixture, so this row is that reagent and C adds no second one), `bacitracin`
(bacitracin A, B and others) and `neomycin_sulfate` (neomycin B and C). All four keep names and `used_by_cells`, and
carry no formula, InChIKey, CID or parts. `neomycin_sulfate` was left for C while its parts named `neomycin` and
`sulfuric_acid`; with no formula it has no parts and is added. No seeded row gives either new mix as a part.

Left for C by hand: ferric ammonium citrate (a mixture) and agarose (record `glytoucan_g32092sk`, a polymer), because
`not_yet.csv` already holds the reagent; and `tocopherol`, whose name says tocopherol, a family of eight compounds,
while its formula and record (CID 14985) are alpha-tocopherol's.

The research README flags two rows. "Tocopherol" is the row above. "Sodium metasilicate" (CID 23266, Na2O3Si) is
not among the added rows: its part `metasilicate` has no row, so it is left for C. Its formula is metasilicate's
and the name is right, but its research alternative names include "Sodium silicate", "Sodium polysilicate",
"Sodium sesquisilicate" and "Sodium silicate glass", water glasses of no fixed formula, which C must drop.

Codes: a code may not start with a digit, so a leading locant is spelled out (`2_propanol` becomes `two_propanol`,
44 rows). Hand codes: `hygromycin_b`, `nystatin`, `mops_sodium`, `taps`, `mes_monohydrate`, `dihydrogen` (H2) and
`hydrogen_ion` (H+). The research part code `hydrogen` means H+.

Names: an alternative name of one character is dropped (amino-acid letters). Names dropped as wrong for the record
in the first pass:
"Gibberellin A67" on HEPES sodium salt, "cellodextrin" and the CNP title on cellobiose, "Trisodium tribromide" on
sodium bromide, "GlutaMAX supplement" on L-alanyl-L-glutamine, "bleomycin/zeocin" on phleomycin D1, a misspelt "Dithiothreitol solutuion", and the monobasic synonyms on tripotassium phosphate.

Name clashes (37, `report.json`, `clashes`): 2 held by A's row (`acetate`, `sulfate`), 8 held by the row whose code is
that name (`bicarbonate`, `choline`, `decane`, `formate`, `maltose`, `pyruvate`, `selenite`, `thioglycolate`), and
27 held by no row's record title, so removed from every row (the maltose and beta-maltose synonyms, "aspartic acid",
"methionine", "tryptophan" and their three-letter codes on the DL and L rows, "amp", "soda", "fe edta",
"fe(iii)-edta", "vitamin b1").

## Alternative names removed in the second pass

A name is matched exactly, without case, and the seed never changes a row a database has, so a name that would
resolve a line to the wrong row is removed. `build.py` lists each removed name under its class and checks that it is
on its row (`report.json`, `removed_names`). 206 names, leaving 2,371 alternative names on the added rows:

| Class | Names | Examples |
|---|---:|---|
| Gene or marker name | 13 | `hph` on hygromycin B, `nat1` on nourseothricin sulfate, `ermB` on erythromycin |
| Use, preparation or strength | 21 | "natMX4 marker drug", "Nitrilotriacetic acid (pH 6.5 with KOH)", "5.9 vol% CH4" |
| Recipe-line debris: list number or cut-off text | 12 | "1. EDTA", "Haemin (dissolved in", "NaOH)" |
| Name of a different compound or product | 52 | "acetic acid" on sodium acetate, "L-lysyl-L-isoleucine" on potassium iodide, "Magnesium Sulfate (MgSO4-7H2O)" on anhydrous magnesium sulfate |
| Name of another stereo form | 19 | "DL-xylose" on D-xylose, "Histidine, DL-" on L-histidine, "R-(+)-Lipoic acid" on racemic lipoic acid |
| Name of the ion on the neutral acid | 32 | "Oleate" on oleic acid, "butyrate" on butyric acid, "nta(3-)" on nitrilotriacetic acid |
| Name of a class, not of one compound | 19 | "alkanes" on hexadecane, "Glycol" on ethylene glycol, "Sodium phosphate" on sodium dihydrogen phosphate |
| Hydrate named with no water count (decision 1b-vi) | 6 | "Magnesium chloride hydrate", "sodium selenite hydrate", "Sodium citrate hydrate" |
| Two letters that read as an element symbol or another compound's code | 9 | "CO" (cobalt) on carbon monoxide, "Mn" on manganese(II) chloride, "AT" on alanyl-tyrosine |
| Product name of a row `not_yet.csv` holds | 8 | see below |
| Encoding damage: a character lost as "?" | 15 | "?-aminobenzoic acid", "?-D-Fructofuranosyl ?-D-glucopyranoside", "(3?)-Cholest-5-en-3-ol" |

Product names `not_yet.csv` holds as their own rows, found by comparing every name of the added rows with the names
in `not_yet.csv`, exactly and by words: "Zeocin" and "Zeocin Selection Antibiotic" on `phleomycin_d1`; "GlutaMAX" and
"GlutaMAX-I" on `l_alanyl_l_glutamine` (GlutaMAX supplement); "insulin" on `insulin_human` (Insulin, source
unspecified); "aqueous ammonia" and "ammonia water" on `ammonium_hydroxide` (Ammonium hydroxide
solution); "DMEM/F-12, HEPES" on `hepes` (DMEM/F-12 21041). "Nystatin" is the name of the `nystatin` row itself.

Kept on purpose: long systematic names (116 on chloramphenicol), "cumate" and "p-cumate" on 4-isopropylbenzoic acid
(the inducer's name for the weighed acid), and spellings with a doubled hyphen ("L--Alanine"), which name the right
compound. Also kept: "Nourseothricin" on `nourseothricin_sulfate`, and "recombinant human insulin" and "insulin,
human recombinant" on `insulin_human`. Each names the reagent its row already is, so C adds no second row for the
`not_yet.csv` rows "Nourseothricin" and "Insulin, recombinant human".

## Rows left for C

129 rows (`report.json`, `left_for_c`):

- 91 name a part that has no seeded row, directly or because that part's own row went to C. 64 part codes are
  missing (`missing_part_codes`). The largest causes are `hydrochloric_acid` and `sulfuric_acid`, which are
  themselves left out because their research parts are the anion alone, and metal atoms (`iron`, `copper`,
  `nickel`, `manganese`, `chromium`, `lithium`, `titanium`, `aluminium`).
- 35 have parts that do not add up: an acid whose part is its anion without H+ (acetic, formic, lactic, nitric,
  phosphoric, sulfuric, hydrochloric acid and others), a sodium salt whose part is the neutral acid (HEPES sodium,
  MOPS sodium, monensin sodium, phenol red sodium), and hydrates whose parts lack the water (`d_maltose_monohydrate`,
  `trehalose_dihydrate`, `mes_monohydrate`).
- 3 by hand (above).

## Seed cost

The seed loads the catalogue once, checks every missing row in memory with the rules the API uses, and inserts the
accepted rows and their parts in bulk. Measured with a SQLAlchemy statement counter around `seed_species` and a
commit, in a temporary test under `make test-integration` on Sophie's laptop:

| Seed | Before | After |
|---|---|---|
| 547 rows into an empty catalogue | 17.87 s, 6,796 statements | 0.13 s, 6 statements |
| Nothing missing | 0.008 s, 2 statements | 0.005 s, 2 statements |

The six statements are the lock, the codes, the parts, the rows, one insert of the rows and one of the parts.
