# Historical scientific readiness

Use `make scientific-readiness` after the pilot scientist reviews the catalog plan in
[pilot-catalogue.md](pilot-catalogue.md). A synthetic fixture plan proves the software.
It does not give a scientist's approval of a production catalog. The command requires
`MIGRATION_DATABASE_URL` explicitly and never defaults to the application database.
Set the database and `UPLOAD_STORAGE_DIR` to the intended workspace's database and
retained-source storage before running it.

## Inventory

```sh
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --output /private/inventory-new'
```

Read-only inventory is the default. The `--dry-run` option selects it explicitly.
The command uses a read-only repeatable-read snapshot. It creates a private directory
only after the complete scan succeeds. The inventory requires a new output
directory and does not overwrite one.

The `inventory.json` file identifies the schema, catalog and pilot plan and lists
each manifest by content digest. The counts group measurements and assay results
separately. You must not add `assay_projection` counts as independent observations
because they are aliases. A measurement is one stored reading that its source,
column, row index and ingestion job identify.

Each manifest contains at most 1,000 observations from one run and records its
data revision. Manifests contain no observation values or source paths.

- `safe` means the actual creation evidence matches, or the retained reported unit
  and values prove the approved conversion for the whole channel. Apply preserves
  a curated value correction.
- `repairable` means old evidence is insufficient. The retained source bytes
  match their checksum, and an explicit approved source mapping supports queued
  reprocessing.
- `withheld` means the evidence does not support admission. The inventory reports
  rows outside the approved pilot and projection aliases with `preserve`.
  Apply contains other unsafe rows.
- `unresolved` means the retained source bytes are unavailable.
  Known-safe unit evidence can still be safe when the original source is unavailable.
  The independent `source_state` reports that retention limitation.

The command makes no assumption about a missing unit. A reading without a reported
unit is safe only if approval says `absent_unit: adopt_canonical` and the metric
record lists the canonical default. Under
`withhold`, the reading stays withheld. Historical assays need their
reported unit and verified canonical conversion, or a text-only result with
independent evidence for its declared target. The command assigns no numeric
result to text.

## Reviewed apply and optional repair

Review a manifest and its digest before applying it. Drain active ingestion for its
sources. The command refuses pending or running source jobs.

```sh
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --apply /private/inventory-new/MANIFEST_DIGEST.json --expected-digest MANIFEST_DIGEST --actor "Reviewer name" --reason "Reviewed retained source evidence"'
```

Apply rereads the selected evidence under source and run locks. It checks the
catalog, plan, manifest, current run revision and each record's evidence digest.
A changed assumption fails the whole batch. Admission or containment, the run
revision and required audit commit together. The operation does not rewrite values,
quality, operator-confirmed mappings or source files. Apply saves each reading's
review on its channel row.

Add `--enqueue-repair` to queue the existing source reprocess workflow for eligible
sources. The receipt reports queued job IDs and **zero repaired observations**.
Unsafe rows remain contained until a new generation succeeds. Worker failure cannot
make the old values eligible. Run the inventory again after the worker finishes
to verify the new generation and reconcile counts.

Each changed batch advances its run revision. Before applying another batch for
that run, produce and review a fresh inventory. Apply rejects manifests from an
earlier revision of the run. A batch of already admitted records makes no data change.

The command reads up to 1,000 assay records per page. It reads channel rows for
50 acquisitions of one run at a time. Inventory has a 60-second operation budget.
Apply has 10 seconds, with 5-second SQL statements and 250-millisecond lock waits.

Source checksum reads have a 256 MiB limit per file. The command checks the operation
deadline between chunks. Inventory manifests have a 256 MiB total limit, and each
review document has a 4 MiB limit. If an operation exceeds a budget, inventory
publishes nothing and apply saves no partial changes. The command explicitly
reports source files above the checksum budget and does not verify them.

To close production readiness, review the approved plan and actual workspace
inventory. Apply the intended scoped decisions. Wait for queued repairs to finish.
Use a fresh inventory to confirm the remaining exclusions.

Unit evidence and applied reviews hash the metric fields `id`, `code`,
`default_unit_id`, `data_type`, `method`, `basis`, `wavelength`, and
`assay_type`. They also hash `id`, `symbol`, `unit_type`,
`conversion_factor_numerator`, `conversion_factor_denominator`,
`conversion_offset_numerator`, `conversion_offset_denominator`, and `base_unit_id`
for all units in the metric's default unit conversion tree. They hash the units
in ID order. Changes to unrelated metrics, other conversion trees, names and
quality rules preserve admission. Inventory manifests still record the full catalog
for apply validation.

## Superseded evidence restamp

Channel evidence with an older fingerprint is stale even if its unit meaning still
holds. This includes a global catalog digest from before per-metric fingerprints
or an earlier digest for the metric. For each workspace, count the stale evidence
first, then update its fingerprint.

```sh
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --restamp-dry-run'
make scientific-readiness READINESS_ARGS='--workspace WORKSPACE_UUID --plan /private/pilot.json --restamp-apply --actor "Operator name" --reason "Superseded catalogue digest"'
```

Apply updates a channel to its metric's current fingerprint only when the metric
is in the approved plan and all the following evidence checks pass.

- The recorded evidence for each stale row matches the row and the metric's
  current default unit. The evidence covers the metric and version, source,
  effective and canonical unit, and resolution.
- The header unit resolves again through current aliases.
- Every reading's reported value converts again to its stored value under the
  current units.
- If a channel stores values in a different unit from its source, it must also
  hold one finite, non-zero value.

Zero converts under any factor and proves nothing. If the source reported no unit,
apply updates the channel's fingerprint even when the metric's default unit changed.
Such a channel has resolution `absent`, no source or effective unit, and an
empty header unit. The command withholds it under every canonical target.

Every other channel keeps its fingerprint and stays stale. The command counts
the readings in its stale rows by reason under `still_stale`. One row that fails
keeps its whole channel stale. The `examined` and `restamped` counts are counts
of readings.

Both modes read the workspace's stale channels one run at a time. A page takes
whole channels up to 100 channel rows and 100,000 readings and always takes the first.
Each page uses one transaction with the apply budget above. Apply locks the
page's sources and run, and refuses a page with active ingestion. It advances
the run's revision and audits it. Apply leaves values, quality, reviews and mappings
as they are.

Channels that stay stale need the reviewed apply and repair path above.

Print the total across workspaces after a deploy, once the backend is healthy.
The `dcp` command is the Compose alias from `deploy-production.md`.

```sh
dcp exec -T backend python -m app.db.seeds.runner stale-count
```

The command counts the readings in stale channel rows. The total leaves out
archived workspaces. No principal can open them, so their stale readings withhold
nothing anyone can read. Restoring an archived workspace brings its readings back
into the total.
