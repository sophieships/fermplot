# Organisms

The organism catalogue is the global list of species a run can name. It is platform data:
no workspace owns it, and one copy serves every workspace (`workspace-ownership.md`).
The table is `organisms` (`backend/app/models/organisms.py`).

## A row

- A row is one species. A taxon below species, such as the NCBI entry for E. coli K-12, is
  never a row; its name goes in the run's strain.
- `code` is the primary key: the scientific name in lower case with `_` for each space,
  matching `^[a-z][a-z0-9_]*$`, at most 50 characters. No route changes it.
- `scientific_name` is the name NCBI Taxonomy gives for the identifier on the day it is
  read. It has no space at either end, is 1 to 200 characters, and is unique without
  regard to case.
- `ncbi_taxonomy_id` is the identifier in the Taxonomy database of the National Center
  for Biotechnology Information (NCBI). It is positive and unique, and it is the join
  identity: a reader joins published data to an organism by this number, never by the
  name.
- `is_active` says whether the organism can be newly chosen for a run. No route deletes a
  row; a platform admin deactivates one and can reactivate it.

## Routes

| Route | Caller | Answer |
| --- | --- | --- |
| `GET /api/organisms` | Any signed-in caller; a delegated credential with `data:read` | Offset page of active rows by `scientific_name`, then `code`. `include_inactive=true` adds inactive rows. `search` matches `code` or `scientific_name` with `ILIKE`, `_` and `%` literal |
| `GET /api/organisms/{organism_code}` | Same | One row, also when inactive. `404 organism_not_found` for an unknown code |
| `POST /api/organisms` | Platform admin | `201` with the row. `409 organism_code_taken`, `organism_name_taken` or `organism_taxonomy_id_taken`, each with the clashing value |
| `PATCH /api/organisms/{organism_code}` | Platform admin | `200` with the row. Changes `scientific_name`, `ncbi_taxonomy_id` or `is_active`; a body that names `code` is a `422`. `404 organism_not_found`, `409 organism_name_taken`, `409 organism_taxonomy_id_taken` |

Both writes are platform commands serialized by the `organism_catalog` advisory lock
(`workspace-writer-inventory.md`, "Platform commands"). Each change writes one audit row
with target type `organism` and the row's `code`, `scientific_name`, `ncbi_taxonomy_id`
and `is_active` before and after. A `PATCH` that changes nothing writes no audit row.
`ncbi_taxonomy_id` is a JSON integer: `"562"`, `562.0` and `true` are a `422`.

## A catalogue change changes no run

A run that names an inactive organism keeps it, and its detail shows it. A rename shows on
every run that names the organism at its next read. No organism write moves a data
revision (`run-data.md`). The run detail's entity tag includes the named organism's
`updated_at`, so a rename revalidates a cached run detail.

## The run fields

- `runs.organism_code` is optional and refers to `organisms.code`. A row that a run names
  cannot be deleted.
- `runs.strain` is optional free text, at most 200 characters, with no space at either end
  and not empty. It names the strain or cell line inside the organism. A run has a strain
  only when it has an organism. The strain is not a list: no reader can tell that `K-12`
  and `MG1655` are related.
- A run without them behaves as every run did before them. No reader takes a missing
  organism to mean any organism.
- `RunDetail`, and the export bundle's `run.json`, carry `organism` as `{code,
  scientific_name, ncbi_taxonomy_id}` or `null`, and `strain`.
- `GET /api/runs`, `GET /api/runs/facets` and `POST /api/runs/compare` carry the
  organism's `scientific_name` in their `organism` field and facet. The `organism` filter
  is an exact match on it. No code reads or writes `metadata.organism`.

## Setting them on a run

`PATCH /api/runs/{run_id}` (operation `run.update`, workspace scientist or above) sets
`organism_code` and `strain`. It is the only route that changes them on an existing run.

- A field left out of the body leaves its column alone. `null` clears it. A strain is
  trimmed, and `""` or a strain of only spaces clears it too. `organism_code` and `strain`
  are JSON strings or `null`; any other value is a `422`.
- A new `organism_code` that has no row is `422 {"code": "organism_unknown",
  "organism_code": <value>}`; one whose row is inactive is `422 organism_inactive` with
  the same field. The run's current code is accepted even when its row is inactive, so
  the strain of such a run stays editable. The command does not lock the organism row.
- A run left with a strain and no organism is `422 run_strain_without_organism`. The
  database check `chk_runs_strain_needs_organism` is the enforcement; the refusal names
  the cause.
- A refused command changes nothing, including the other fields it carried.
- When the pair `(organism_code, strain)` changes, the run's data revision moves once,
  also when the same command renames the run or moves its origin (`run-data.md`,
  "Scientific identity and invalidation scope"). The computed responses and saved tables
  of a study that reads the run become stale. A command that sends the current values
  moves nothing and writes no audit row.
- The audit row's `before` and `after` carry both fields.
- An archived run takes the command, as it takes a rename.
- A run the caller cannot see is the generic `404 not_found`; a viewer or technician on a
  visible run is `403 workspace_permission_denied`.

The run page sets them from "Set organism" in the run's actions menu. Its list is
`GET /api/organisms` (active rows), plus the run's current organism when that row is
inactive.

## Seed

The migration seeds these rows. Each identifier, name and rank `species` was read from
NCBI's E-utilities (`esearch` on `<name>[Scientific Name]`, then `esummary` on the
identifier) on 2026-11-27.

| code | scientific name | NCBI Taxonomy |
| --- | --- | --- |
| `escherichia_coli` | Escherichia coli | [562](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=562) |
| `bacillus_subtilis` | Bacillus subtilis | [1423](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=1423) |
| `bacillus_licheniformis` | Bacillus licheniformis | [1402](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=1402) |
| `corynebacterium_glutamicum` | Corynebacterium glutamicum | [1718](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=1718) |
| `pseudomonas_putida` | Pseudomonas putida | [303](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=303) |
| `saccharomyces_cerevisiae` | Saccharomyces cerevisiae | [4932](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=4932) |
| `komagataella_phaffii` | Komagataella phaffii | [460519](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=460519) |
| `yarrowia_lipolytica` | Yarrowia lipolytica | [4952](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=4952) |
| `penicillium_chrysogenum` | Penicillium chrysogenum | [5076](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=5076) |
| `penicillium_rubens` | Penicillium rubens | [1108849](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=1108849) |
| `aspergillus_niger` | Aspergillus niger | [5061](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=5061) |
| `trichoderma_reesei` | Trichoderma reesei | [51453](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=51453) |
| `cupriavidus_necator` | Cupriavidus necator | [106590](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=106590) |
| `zymomonas_mobilis` | Zymomonas mobilis | [542](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=542) |
| `vibrio_natriegens` | Vibrio natriegens | [691](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=691) |
| `clostridium_acetobutylicum` | Clostridium acetobutylicum | [1488](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=1488) |
| `clostridium_autoethanogenum` | Clostridium autoethanogenum | [84023](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=84023) |
| `lactococcus_lactis` | Lactococcus lactis | [1358](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=1358) |
| `streptomyces_coelicolor` | Streptomyces coelicolor | [1902](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=1902) |
| `cricetulus_griseus` | Cricetulus griseus | [10029](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=10029) |
| `homo_sapiens` | Homo sapiens | [9606](https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=9606) |

Chinese hamster ovary (CHO) cells are `cricetulus_griseus`; human embryonic kidney
(HEK293) cells are `homo_sapiens`. Penicillium chrysogenum and Penicillium rubens are two
rows because NCBI holds two species.

## The corpus

The synthetic manifest keeps one `organism` string per entry. The corpus loader
(`backend/app/db/corpus/organisms.py`) sets the run's organism and strain from it:

| manifest `organism` | `organism_code` | `strain` |
| --- | --- | --- |
| `E. coli BL21(DE3)` | `escherichia_coli` | `BL21(DE3)` |
| `E. coli K-12` | `escherichia_coli` | `K-12` |
| `CHO-K1` | `cricetulus_griseus` | `CHO-K1` |
| `CHO-DG44` | `cricetulus_griseus` | `CHO-DG44` |
| `Komagataella phaffii` | `komagataella_phaffii` | none |
| `Pichia pastoris MutS` | `komagataella_phaffii` | `MutS` |
| `Saccharomyces cerevisiae` | `saccharomyces_cerevisiae` | none |
| `Bacillus subtilis` | `bacillus_subtilis` | none |
| `Bacillus licheniformis` | `bacillus_licheniformis` | none |
| `Penicillium chrysogenum` | `penicillium_chrysogenum` | none |
| `Penicillium rubens` | `penicillium_rubens` | none |

Before it writes, also in a dry run, the loader refuses a string outside this table
(`corpus_organism_unknown`, with the string) and a mapped code with no active row
(`corpus_organism_unavailable`, with the code). Adoption compares the stored manifest, not
the run, so a later change to an adopted run's organism stands.
