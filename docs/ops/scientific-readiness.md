# Historical scientific readiness

Use `make scientific-readiness` after the pilot scientist has reviewed the catalogue
plan described in [pilot-catalogue.md](pilot-catalogue.md). A synthetic fixture plan
proves the software; it is not a scientist's approval of a production catalogue.
The command requires `MIGRATION_DATABASE_URL` explicitly and never defaults to the
application database. Set the database and `UPLOAD_STORAGE_DIR` to the intended
workspace's database and retained-source storage before running it.

## Inventory

```sh
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --output /private/inventory-new'
```

Read-only inventory is the default; `--dry-run` selects it explicitly. It uses a
read-only repeatable-read snapshot. A private directory appears
only after the complete scan succeeds. `inventory.json` identifies the schema,
catalogue and pilot plan and lists each content-addressed manifest. Counts partition
measurements and assays separately; `assay_projection` counts are aliases and must
not be added as independent observations. Owner-scoped curated rows without a run
are included as unresolved. No observation values or source paths appear in manifests.
Each manifest contains at most 1,000 observations from one run and pins its data
revision. The inventory requires a new output directory and does not overwrite one.

- `safe`: actual creation evidence matches, or retained raw/reported unit evidence
  proves the approved conversion. A curated value correction is preserved.
- `repairable`: old evidence is insufficient, retained source bytes match their
  checksum, and an explicit approved source mapping supports queued reprocessing.
- `withheld`: evidence does not support admission. Rows outside the approved pilot
  and projection aliases are reported with `preserve`; other unsafe rows are contained.
- `unresolved`: required run lineage or retained source bytes are unavailable.
  Known-safe unit evidence can still be safe when the original source is unavailable;
  the independent `source_state` reports that retention limitation.

Missing units are not assumed. A measurement that reported no unit is safe only when
its approval says `absent_unit: adopt_canonical` and the canonical unit was recorded as
the metric default; under `withhold` it stays withheld.
Historical assays need their reported unit and verified canonical conversion, or a
text-only result whose declared target is independently known. No numeric result is
invented for text.

## Reviewed apply and optional repair

Review a manifest and its digest before applying it. Drain active ingestion for its
sources; the command refuses pending or running source jobs.

```sh
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --apply /private/inventory-new/MANIFEST_DIGEST.json --expected-digest MANIFEST_DIGEST --actor "Reviewer name" --reason "Reviewed retained source evidence"'
```

Apply rereads the selected evidence under source and run locks and checks the
catalogue, plan, manifest, current run revision and every record's evidence digest.
A changed assumption fails the whole batch. Admission or containment, the run revision
and required audit commit together. The operation does not rewrite values, quality,
operator-confirmed mappings or source files. Orphan batches are inventory-only because
they have no run revision to protect a scoped apply.

Add `--enqueue-repair` to queue the existing source reprocess workflow for eligible
sources. The receipt reports queued job IDs and **zero repaired observations**.
Unsafe rows remain contained until a new generation succeeds. Worker failure cannot
make the old values eligible. Re-inventory after the worker finishes to verify the
new generation and reconcile counts.

Each changed batch advances its run revision. Before applying another batch for that
same run, produce and review a fresh inventory; manifests from its earlier revision
are intentionally rejected. A batch of already admitted records makes no data change.

SQL pages are limited to 1,000 records. Inventory has a 60-second operation budget;
apply has 10 seconds, with 5-second SQL statements and 250-millisecond lock waits.
Source checksum reads are capped at 256 MiB per file and check the operation deadline
between chunks. Inventory manifests are capped at 256 MiB in total; review documents
are capped at 4 MiB each. Exceeding a budget produces no published inventory or partial
apply. Source files above the checksum budget are explicitly reported, not verified.

Production readiness remains open until the approved plan and actual workspace
inventory are reviewed, the intended scoped decisions are applied, queued repairs
complete, and a fresh inventory confirms the remaining exclusions.

Unit evidence and applied reviews hash the metric fields `id`, `code`,
`default_unit_id`, `data_type`, `molar_mass`, `method`, `basis`, `wavelength`, and
`assay_type`. They also hash `id`, `symbol`, `unit_type`,
`conversion_factor_numerator`, `conversion_factor_denominator`,
`conversion_offset_numerator`, `conversion_offset_denominator`, and `base_unit_id`
for all units in its default unit's conversion tree, ordered by id. Unrelated
metrics, other conversion trees, names, and quality rules preserve admission.
Inventory manifests still pin the full catalogue for apply validation.

## Superseded evidence restamp

Normalized evidence recorded under a superseded fingerprint (a global catalogue digest
from before the per-metric fingerprint, or a metric's earlier digest) is stale even
when its unit meaning still holds. Count it, then restamp it, per workspace:

```sh
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --restamp-dry-run'
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --restamp-apply --actor "Operator name" --reason "Superseded catalogue digest"'
```

A row is restamped with its metric's current fingerprint only when its metric is in
the approved plan, its recorded evidence (metric and version, source, effective and
canonical unit, resolution) matches the row and the metric's current default unit, and
its retained raw value re-resolves through current aliases and re-converts to the
stored value under the current units. A row whose source reported no unit (resolution
`absent`, no source, effective or assumed unit, an empty raw unit) and that has no unit
review is restamped even when its metric's default unit changed: it is withheld as
`reported_unit_missing` under every canonical target. Every other row keeps its
fingerprint, stays stale, and is counted under `still_stale` by reason; stale rows without a run
(`run_lineage_missing`) or without a curated measurement (`uncurated`) are counted
there too. Both modes walk the workspace's stale rows one run at a time, at most 1,000
rows per page, one transaction each with the apply budget above; apply locks the page's
sources and run, refuses a page with active ingestion, advances the run's revision and
audits it. Values, quality, reviews and mappings are not
changed. Rows that stay stale need the reviewed apply and repair path above.

Print the total across workspaces after a deploy, once the backend is healthy (`dcp` is
the compose alias from `deploy-production.md`):

```sh
dcp exec -T backend python -m app.db.seeds.runner stale-count
```

It reads every normalized row (about two minutes on alpha), so container startup does
not run it. The total leaves out archived workspaces: no principal can open them, so
their stale rows withhold nothing anyone can read. Restoring an archived workspace
brings its rows back into the total.
