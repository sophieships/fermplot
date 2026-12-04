# Species seed build for #206 pull request C, 2026-11-27

How the compounds B left and the materials from the research list became rows of
`backend/app/db/seeds/species.csv`. The [build evidence for B](2026-11-27-species-seed-build.md)
records the research checks each compound passed.

## Offline build

The Python build ran offline with RDKit 2026.9.2. It reproduced B's seed byte for byte, then appended
the part species, compounds, and materials in that order. It also recorded counts and decisions.
The resulting seed file has 197,687 bytes, 1,203 lines, and SHA-256 prefix `6f248421dd4f`.

## Inputs

| Input | Bytes | Lines | SHA-256 prefix |
|---|---:|---:|---|
| Checked compounds | 1,454,121 | 673 | `564bb0d299f7` |
| Corrected compound records | 28,948 | 12 | `037a9103c285` |
| Research material list | 219,073 | 588 | `52c04dd1c77c` |
| Research check results | 256,280 | 691 | `fa3dff06bcfa` |
| 16 saved PubChem property responses (names and bytes, in name order) | 514,708 | | `c21c837f860d` |
| Seed through A | 7,801 | 54 | `b6ee558f84d2` |
| Seed through B | 113,152 | 548 | `ad25675ba39d` |
| Merged research catalog | 824,794 | 1,278 | `b0a057178f8e` |

| Build component | SHA-256 prefix |
|---|---|
| Main build script | `59ebdad182bb` |
| B build script adapted to return rows | `e38b68826ee2` |
| Part and compound decisions | `d3a01accc25f` |
| Material build script | `bffbf3ce1b56` |
| Material decisions | `675d6ae0796c` |

## Counts

Counts from the build report.

| Step | Rows |
|---|---:|
| A's and B's rows, unchanged | 547 |
| Rows B left for C | 129 |
| of these, added as compounds | 126 |
| of these, left out | 3 |
| Part species added, each given by an added compound | 58 |
| Research materials in `not_yet.csv` | 587 |
| of these, left out | 74 |
| of these, merged into another material as one reagent | 43 |
| Added by the one split | 1 |
| Materials added | 471 |
| Rows in `species.csv` | 1,202 |

## Part species

A part is a fragment of a compound's checked record. RDKit reads the SMILES from the research checks or the
saved record and gives each fragment's formula, charge and InChIKey. The build matches a fragment to a seeded
row by InChIKey or to a research part by formula and charge. Any remaining fragment must have a manual part
decision (`PART_NAMES`) for the build to proceed.

12 parts have their own saved record. The build checks that its formula and charge equal the fragment's, and stores
the CID and the printed mass, which the seed test checks: `aminolevulinic_acid` 137, `trimethylglycinium` 248,
`pyridoxal` 1050, `thiamine_diphosphate_cation` 1132, `trimethylamine` 1146, `methylthioninium` 4139, `methylamine`
6329, `azide` 33558, `vanadyl` 34008, `oxide` 190217, `l_canavanine` 439202, `viomycin` 135398671. The other 46 store
the computed InChIKey and no CID; their formulas add up to the record formulas of the compounds that give them, which
the seed test checks: ampicillinate, ascorbate, atp_2, benzoate, benzylpenicillinate, butyrate, carbenicillin_2,
chromium_3, d_pantothenate, dihydrogen_edta_2, dithionite, dl_lactate, glycerol_1_phosphate_2,
glycerol_2_phosphate_2, hepes_anion, hexametaphosphate, hydrogen_citrate_2, hydrogen_edta_3, hydrogen_l_tartrate,
hydrogen_selenite, hydrogen_sulfite, l_malate_2, l_tyrosinate_2, lithium, menadione_bisulfite_anion, metabisulfite,
metasilicate, metavanadate, monensin_anion, mops_anion, nitrilotriacetate, oleate, orthovanadate, phenol_red_anion,
phenoxyacetate, phenylacetate, propionate, resazurin_anion, salicylate, tartrate_2, tetraborate, tetrathionate,
thiosulfate_2, tin_2, titanium_3, valproate.

A part has a name and no alternative names: no recipe writes a part alone, and the saved synonyms are not cleaned. Its
`used_by_cells` is the value every compound giving it has, else `not_known`; `oxide` is `yes` from zinc oxide.

## Compounds

| Rule that set the parts (`compounds.rules`) | Rows |
|---|---:|
| The record's fragments | 99 |
| The same after each single metal–halogen bond is broken into two ions, as A's cobalt chloride hexahydrate: the aluminum, chromium(III), copper(II), nickel(II), tin(II) and titanium(III) chlorides | 9 |
| An acid gives its seeded ion (InChIKey with the protonation letter of the charge) and hydrons: acetic, formic, D- and L-lactic, hydrochloric, L-glutamic, nicotinic, oxalic, phosphoric, pyruvic, selenious, sulfuric, thioglycolic acid | 13 |
| The same where InChI writes the ion with its own skeleton, so the ion is the research part of that formula and charge: hydrogen sulfide, nitric and tungstic acid | 3 |
| The same with a new ion: `lactic_acid` gives `dl_lactate` | 1 |
| One unit, no parts: `alpha_tocopherol` | 1 |

A row whose parts do not add up in every element and in charge is left out; none was. 51 rows have other parts than
the research's (`parts_differ_from_research`): it named the neutral acid where the record holds the ion (calcium
propionate gives `propionate`), a code with no row (`aluminium`, `5_atp`, `o_v_o_o`), or a hydrate's anhydrous salt
(aluminum chloride hexahydrate gives aluminum, chloride and water).

Left out (`LEAVE_OUT`): agarose (`glytoucan_g32092sk`), a polymer, and ferric ammonium citrate, a mixture, which
`not_yet.csv` holds as materials; `sodium_sulfide`, whose record, CID 237873, is HNa2S+ with charge +1, not Na2S, and
no saved file holds an Na2S record.

Hand decisions:

- Tocopherol: "Tocopherol" names a family of eight. C adds the record, CID 14985, as `alpha_tocopherol`
  "alpha-Tocopherol" and drops the name "Tocopherol", which then finds no row.
- G418: `geneticin_sulfate` gives 1 `geneticin` and 2 `sulfuric_acid`, which C adds, and adds up. "G418 sulfate" and
  "G418" find it.
- `FRAGMENT_SAME_AS`: the stereo record of `blasticidin_s` in blasticidin S hydrochloride, and the open-chain record
  of `d_glucosamine` in its salt, are those rows.
- `COMPOUND_RENAME`, with the research name kept as an alternative name where a recipe writes it:
  `cocarboxylase_inn_dcf_jan` "Cocarboxylase (INN:DCF:JAN)" to `thiamine_pyrophosphate_chloride` "Thiamine
  pyrophosphate chloride" ("cocarboxylase" and "thiamine pyrophosphate" are B's `thiamine_pyrophosphate`);
  `benzeneacetic_acid_potassium_salt_1_1` to `potassium_phenylacetate`; `phosphoric_acid_disodium_salt_heptahydrate`
  to `disodium_hydrogen_phosphate_heptahydrate`, as B's other hydrates; names "MOPS sodium salt" on `mops_sodium` and
  "Trehalose dihydrate" on `trehalose_dihydrate`.

Names dropped from compounds by hand (`COMPOUND_DROP_NAMES`, 85, each checked to be on its row):

| Class | Names | Example |
|---|---:|---|
| A different compound or product | 23 | scutellarein glucuronide on sodium dithionite |
| Another stereo form | 13 | "Na2-DL-malate" on disodium L-malate |
| Use or preparation | 10 | "Tris-HCl buffer" |
| Names another reagent as often | 9 | "amp", "Titanium chloride" |
| Gene or marker | 8 | "AmpR", "bsd", "aadA" |
| Water glass, no fixed formula | 8 | "Sodium silicate", "Sodium polysilicate", "Sodium sesquisilicate", "Sodium silicate glass" on sodium metasilicate |
| Recipe-line debris | 5 | "or Na2S2O3 x 5 H2O" |
| The ion on the salt or acid | 5 | "mercaptoacetate" on thioglycolic acid |
| A class | 2 | "penicillins", "Hydrochloride" |
| A strength (1b-iii) | 1 | "conc. HCl" |
| Hydrate with no water count (1b-vi) | 1 | "L-cysteine hydrochloride hydrate" |

49 names an A or B row holds were dropped from C's rows (`names_held_by_a_or_b`): for example "Ampicillin" on
`ampicillin_sodium`, "Kanamycin" on `kanamycin_sulfate`, "Blasticidin S" on `blasticidin_s_hydrochloride`, "MEA" on
malt extract (B's `ethanolamine`), and twelve Fe-EDTA spellings on `monoferric_edetate` (B's `iron_iii_edta`).

## Materials

A material has the research name or its rename, a code from that name (lower case, `_` for other characters, a
leading digit spelled out, cut at an underscore to 50 characters), charge 0, and no formula, InChIKey, CID or parts.
Its alternative names are the merged catalog's names as written, less trademark signs, a trailing reference number
and a trailing `*` or `:`, plus the research name of each merged row. The build drops a name with a strength (a number
with %, M, N, ×, mL, g/L, U/mL or °, w/v, v/v, "dil.", a ratio, Baumé), with "?" or an HTML entity, with no letters,
or of one character.

### Left out (74, `materials.left_out`)

- Already seeded (3): "Nourseothricin" (`nourseothricin_sulfate`), "Insulin, recombinant human" (`insulin_human`),
  "Nystatin" (`nystatin`).
- One solute at a strength (61, 1b-iii): the solute row is the reagent; the strength is a solution line (#135).
  - `acetic_acid`: Acetic acid 96%, basis unspecified.
  - `ammonium_hydroxide` (11): Ammonium hydroxide solution; Ammonium hydroxide dilution 10%, 12.5% and 25% v/v;
    Aqueous ammonia 15%, 16%, 25% and 28%; Aqua ammonia 20.5°, 25° and 26° Baumé.
  - `hydrochloric_acid` (4): Concentrated hydrochloric acid, assay unspecified; stock 5 M; 36%; 37%.
  - `phosphoric_acid` (7): Phosphoric acid 25%, stock 2 M, stock 3 M; Orthophosphoric acid 85%, and 75%, 80% and
    85% technical grade.
  - `potassium_hydroxide` (6): stock 2 M, 2 N, 3 M and 5 M; 45%; 50%.
  - `sodium_hydroxide` (6): solution 40%; stock 1 M; stock 2 N; 50%; 50% diaphragm grade; 50% membrane grade.
  - `sulfuric_acid` (8): 25%; stock 1 M; 96%; 93%, 98%, 99% and 100% technical grade; 60° Baumé technical grade.
  - `glucose` (6): Glucose concentrate; feed 65% and 70%; stock 10% w/v, 20% and 50% w/v (Paciello).
  - `d_glucose_monohydrate` (2): PAN glucose monohydrate feed 60% and stock 50%.
  - `magnesium_sulfate` (2): stock 1 M; Ben David magnesium sulfate stock.
  - `magnesium_sulfate_heptahydrate` (2): PAN magnesium sulfate stock, and stock 2 M.
  - `thiamine_hydrochloride` (2): PAN thiamine hydrochloride stock; stock 1 M.
  - One each: Sodium bicarbonate 7.5% solution; Glycerol feed 50% w/v; Calcium chloride stock 0.1 M; Thiamine
    hydrochloride dihydrate stock 1 M.
- A grade of one seeded compound (5): D-Glucose monohydrate, industrial grade; Dextrose, technical grade; Glycerol
  solution, USP-NF; Refined glycerol solution; Magnesium sulfate heptahydrate, technical grade.
- Seeded gases at a ratio (2, a composition, #135): hydrogen and carbon dioxide 80:20; nitrogen and carbon dioxide
  80:20.
- Covers several seeded reagents (1): "yeast nitrogen base", the three Yeast Nitrogen Base rows. The name is also
  dropped from the row merged into "Yeast Nitrogen Base, without amino acids".
- Not one reagent (2): "industrial antifoam blend antifoam plus dispersa", two plant blends of an antifoam and a
  dispersant that are rows (AF_B with D_B, AF_Z with D_Z); "palladium catalysed hydrogen reduction", a method whose
  hydrogen is `dihydrogen`.

### Merged (43 into 38, `MERGE`)

One reagent written twice; the first keeps the row and takes the names. Antibiotic–antimycotic ← its 100x;
Penicillin–streptomycin ← its 100x; Hop acids ← its slug; Antifoam A Concentrate ← antifoam a; Struktol J 673 A ←
struktol j 673, Struktol J 673 dilution 10%; Dow Corning 1510 ← its 1:10 dilution; Pluronic PE 6100 ← Pluronic 6100
PE; Polysorbate 40 ← Tween 40; Gibco EfficientFeed B ← gibco cho cd efficientfeed b; Gibco EfficientFeed A and B ← its
second spelling; ActiCHO Feed A and B ← ActiCHO Feed-A and Feed-B; CD CHO medium, CD FortiCHO medium ← their gibco
slugs; Transferrin, human holo ← human transferrin; Dextran sulfate ← dextran sulfate sodium; Crude glycerol ← crude
glycerol biodiesel; Whey powder ← whey powder sweet dried; Dextrin ← Dextrin, source unspecified; Sugar beet molasses
← beet molasses; Sugarcane molasses ← cane molasses; Corn syrup ← the glucose syrup slug; Corn starch ← maize starch,
Corn starch, native food grade; Starch ← starch; Syngas ← its slug; M9 salts ← DSMZ M9 salts 10×, OpenWetWare M9 salts
1× and 5×; Fermentation Basal Salts medium, Invitrogen ← its pichia slug; PTM1 trace salts ← its pichia slug; Terrific
Broth potassium phosphate stock ← Terrific Broth phosphate buffer (OpenWetWare); Wolfe's mineral solution ← its slug;
Wolfe's vitamin solution ← Wolin vitamins 10×; Tryptone ← Casein peptone, Pancreatic digest of casein; Trypticase
peptone ← Trypticase; Meat peptone ← peptone meat; Polypeptone ← Polypeptone Peptone; Yeast Nitrogen Base, without
amino acids ← its with-ammonium-sulfate spelling; Brain heart infusion ← its broth; Lactobacilli MRS broth ← mrs broth;
Ground beef ← ground beef chopped meat base.

### Renamed, split, names moved

51 renames (`RENAME`): a slug becomes the printed name ("gibco dynamis agt medium" to "Gibco Dynamis AGT medium");
"source unspecified", "water unspecified" and like qualifiers leave the name ("Insulin", "Starch", "Iron(III) sulfate
hydrate", "Methotrexate hydrate"); a strength leaves it ("M9 salts", "PAN medium stock", the two Pichia fed-batch
feeds); "vegetable oil as antifoam" to "Vegetable oil"; "marine peptone fish by product hydrolysate" to "Fish
peptone".

Split: "merck cellvento cho 220 medium and feed 220" is "Merck Cellvento CHO-220 medium" and a new row "Merck
Cellvento Feed-220" (name "Cellvento Feed-220").

Moved (`MOVE_NAMES`): "P2000", "PPG 2000", "polypropylene glycol 2000" and "Pluriol P2000" to Polypropylene glycol
P2000; "Lab-Lemco" to Lab-Lemco beef extract.

### Names dropped (386, `materials.names_removed`)

By name (`DROP_NAMES`), by pattern (`DROP_MATCHING`) or by the build. The build stops if a listed name or a pattern
matches no name of its row.

| Class | Names | Example |
|---|---:|---|
| A different product or compound | 174 | "Calf serum" on fetal bovine serum, "Wheat starch" on corn starch |
| Generic name of many reagents | 46 | "DMEM/F-12" on DMEM/F-12 21041 |
| A strength (1b-iii) | 43 | "Antibiotic-Antimycotic (100X)" |
| Another polysorbate (pattern) | 24 | "PEG-10 Sorbitan laurate" on polysorbate 20 |
| Recipe-line debris or a preparation note | 20 | "Filtered sea water to" |
| Trade name of a product made from it (pattern) | 19 | "BiNFi-s SFo 2002" on chitin |
| Prepared salt water (pattern) | 15 | "Artifical sea water" on seawater |
| A branded or numbered product with its own row | 14 | "Lab-Lemco" on beef extract |
| A class | 10 | "streptogramin" on virginiamycin |
| Research slug | 8 | "crude glycerol biodiesel" |
| Two letters that name other things | 4 | "AA", "RB", "SM", "DS" |
| Chain-end variant of the polymer | 3 | "(1,4-beta-D-Glucosyl)n+1" |
| No letters | 3 | "1138859010" |
| Damaged; several reagents; definite hydrate (1b-vi) | 1 each | "?-Chitin"; "yeast nitrogen base"; "VOSO4 x H2O" |

### Name clashes (27, `name_clashes`)

A name A or B holds stays with that row. A name on two C rows stays with the row whose code or name it is (24, for
example "bacto tryptone" on `bacto_tryptone`, not `tryptone`). Three name two reagents and leave every row: "antifoam
a" (Antifoam A Concentrate and Emulsion), "cotton seed flours" (the 55% and 58% protein grades) and "yeastolate"
(yeast autolysate and yeast extract).

### used_by_cells (1b-iv)

The default is the research build's `default_used`. It reads the name, then the category and subcategory; the first
match sets the value.

| Reads | Value | Rows |
|---|---|---:|
| name has citrat, citric, tween, polysorbate or the word oil (two roles) | `not_known` | 35 |
| amino acid | `yes` | 0 |
| carbon source or nitrogen source | `yes` | 195 |
| vitamin | `yes` | 2 |
| buffer or pH control; chelator, or EDTA, nitrilotriacetic or EGTA in the name | `no` | 0 |
| antifoam | `no` | 74 |
| antibiotic, antifungal, contamination or selection | `no` | 14 |
| inducer | `no` | 0 |
| major mineral or trace | `yes` | 23 |
| CHO media or medium | `yes` | 42 |
| anything else (gases, products, solvent) | `not_known` | 12 |

Set by hand (`USED`, 74):

- `yes`, complex medium or natural nutrient (39): broths, agar bases, bloods, sera, rumen fluid, plant materials and
  meals filed under additives.
- `no`, a physical or protective role (14): dextran sulfate, sodium dextran sulfate 5000, polyvinyl alcohol, Gibco
  Anti-Clumping Agent, methylcellulose, catalase, Triton X-100, perfluorodecalin, AmberLite XAD16N, Diaion HP20, agar,
  Gelrite, R agar, agarose.
- `not_known`, a fatty-acid ester or vegetable-oil antifoam (7): Antifoam O-30, Struktol J 600, J 600 A, J 633,
  J 660 R, J 673 A, AF_Z.
- `yes`, trace elements filed under "Trace elements and chelators", which the default reads as a chelator (7): Metals
  44 (DSMZ 590), selenite–tungstate solution, trace element solution, Wolfe's mineral solution, and iron(III),
  manganese(II) and vanadyl sulfate hydrate.
- `yes`, potassium and sodium phosphate buffer (2), as the seeded phosphate salts.
- One each: phosphate-treated dairy starter medium `yes` (filed under antibiotics); branched volatile fatty acid
  mixture `yes` (a growth factor for rumen anaerobes); anaerobic digester sludge fluid `not_known`; neomycin
  fermentation product `no` (an antibiotic); Silicone oil DC 710 `no` (a silicone antifoam read as an oil).

Compounds keep the research default, so trace-metal salts filed under "Trace elements and chelators" read `no` in A,
B and C alike, for example `aluminum_chloride_hexahydrate`.

### Element fractions (26, `materials.fractions`)

Only where the research gives a value with a cited source. No such row has a formula, and `fraction_source` names the
table and the URL.

| Row | C | N | Source |
|---|---:|---:|---|
| Delactosed permeate | 0.060 | 0.0025 | UC Davis whey-permeate study, Table 3.2, wet basis |
| Whey permeate | 0.077 | 0.0016 | the same, Table 5.1, wet basis |
| Yeast extract | | 0.108 | the same, Table 4.1, as supplied |
| Bacto Yeast Extract | | 0.109 | University of Bremen thesis, Table 3.S2 |
| Bacto Peptone | | 0.133 | the same |
| Bacto Casamino Acids | | 0.108 | the same |
| Corn steep liquor | | 0.035 | University of Yamanashi thesis, Table 3.2, as supplied |
| Tryptone | | 0.1331 | ITW Reagents product information 403682 |

Per 1a these nitrogen sources carry no carbon fraction, though UC Davis Table 4.1 gives one for yeast extract.

18 polymers carry a carbon fraction the research computed for the dry polymer: Pluronic PE 3100, 4300, 6100, 6200,
6400, 8100 and 10100 and poloxamer 124, 237, 338 and 407 from the EO share by mass (C2H4O and C3H6O repeats, no end
groups; BASF tables), and polypropylene glycol P400, P425, P725, P1000, P1200, P2700 and P4000 from the C3H6O repeat
and an H2O end group at the nominal Mn (Sigma-Aldrich). The values are 0.558 to 0.618. Not seeded: the
polydimethylsiloxane carbon fraction, which has no cited source.

### What the table cannot hold

- The composition of a medium, feed, stock or solution: the strength rows, M9 salts, trace and vitamin solutions, CHO
  media and feeds, and one-paper stocks carry names and `used_by_cells` only (#135).
- The ratio of a gas mixture (#135).
- The ash, moisture and amino nitrogen of a complex material: `ash_fraction` is for an empirical formula only, and a
  fraction is total nitrogen.
- The water of a hydrate of unstated water (1b-vi): such rows are materials with no formula.
- The basis of a fraction (wet, dry, as supplied): it is in the source text only.
