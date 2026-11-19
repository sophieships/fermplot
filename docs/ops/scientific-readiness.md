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
not be added as independent observations. A measurement is one stored point, named by
its source, column, row index and ingestion job. No observation values or source paths
appear in manifests.
Each manifest contains at most 1,000 observations from one run and pins its data
revision. The inventory requires a new output directory and does not overwrite one.

- `safe`: actual creation evidence matches, or the retained reported unit and values
  prove the approved conversion for the whole channel. A curated value correction is
  preserved.
- `repairable`: old evidence is insufficient, retained source bytes match their
  checksum, and an explicit approved source mapping supports queued reprocessing.
- `withheld`: evidence does not support admission. Rows outside the approved pilot
  and projection aliases are reported with `preserve`; other unsafe rows are contained.
- `unresolved`: retained source bytes are unavailable.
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
operator-confirmed mappings or source files. A measurement's review is stored on its
channel row.

Add `--enqueue-repair` to queue the existing source reprocess workflow for eligible
sources. The receipt reports queued job IDs and **zero repaired observations**.
Unsafe rows remain contained until a new generation succeeds. Worker failure cannot
make the old values eligible. Re-inventory after the worker finishes to verify the
new generation and reconcile counts.

Each changed batch advances its run revision. Before applying another batch for that
same run, produce and review a fresh inventory; manifests from its earlier revision
are intentionally rejected. A batch of already admitted records makes no data change.

Assay pages are limited to 1,000 records, and channel rows are read 50 acquisitions of
one run at a time. Inventory has a 60-second operation budget;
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

Channel evidence recorded under a superseded fingerprint (a global catalogue digest
from before the per-metric fingerprint, or a metric's earlier digest) is stale even
when its unit meaning still holds. Count it, then restamp it, per workspace:

```sh
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --restamp-dry-run'
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --restamp-apply --actor "Operator name" --reason "Superseded catalogue digest"'
```

A channel is restamped with its metric's current fingerprint only when its metric is in
the approved plan, the recorded evidence of each stale row (metric and version, source,
effective and canonical unit, resolution) matches the row and the metric's current
default unit, its header unit re-resolves through current aliases, and every point's
reported value re-converts to its stored value under the current units. A channel stored
in another unit than its source must also hold one finite, non-zero value: zero converts
under any factor and proves nothing. A channel whose source reported no unit (resolution
`absent`, no source or effective unit, an empty header unit) is restamped even when its
metric's default unit changed: it is withheld under every canonical target. Every other
channel keeps its fingerprint and stays stale, and the points of its stale rows are
counted under `still_stale` by reason. One row that fails keeps its whole channel stale.
`examined` and `restamped` count points. Both modes walk the workspace's stale channels
one run at a time. A page takes whole channels while they fit in 100 channel rows and
100,000 points, and always takes the first. Each page is one transaction with the apply
budget above; apply locks the page's sources and run, refuses a page with active
ingestion, advances the run's revision and audits it. Values, quality, reviews and
mappings are not changed. Channels that stay stale need the reviewed apply and repair path
above.

Print the total across workspaces after a deploy, once the backend is healthy (`dcp` is
the compose alias from `deploy-production.md`):

```sh
dcp exec -T backend python -m app.db.seeds.runner stale-count
```

It counts the points of stale channel rows. The total leaves out archived workspaces:
no principal can open them, so their stale points withhold nothing anyone can read.
Restoring an archived workspace brings its points back into the total.
