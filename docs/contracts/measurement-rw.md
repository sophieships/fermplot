# Measurement storage, curation, and ingestion generations

Storage layers, quality rules, scientist curations, point overrides, atomic generation replacement, and curation replay on reprocess.

## Stored layers and channel rows

Time-series ingestion writes `measurements_raw`, `measurements_normalized`, per-row curated `measurements`, and chunked curated `measurement_channels` rows (about 100,000 points per chunk; chunk splits keep readings from the same source row together). Readings whose unit state is `explicit_unresolved` or `incompatible` are marked `suspect` in normalization and omitted from curated channel rows. Plots, exports, comparisons, quality review (`GET /api/data/normalized`), and response jobs read channel rows combined with active point overrides.

Channel rows stay inside PostgreSQL rather than external Parquet files so transactions, backups, and workspace foreign keys cover them. Reads fetch whole channels per run rather than cross-run time ranges, so per-channel array rows outperform row-oriented compression such as TimescaleDB. The server filters and thins series in Python rather than unnesting arrays inside PostgreSQL.

Each channel row pins its `metric_mapping_id`; database checks forbid deleting a mapping still referenced by a channel row.

## Quality and validation flags

Quality is a closed vocabulary (`good`, `suspect`, `bad`) enforced by database CHECK constraints across measurements, overrides, and assay results. A `NULL` channel quality array denotes all `good` readings. Physical range violations can mark a reading `suspect`; advisory threshold warnings leave quality unchanged.

## Curations and point overrides

Scientist curations (`curation_actions`) execute on `run_scoped_command` with required `Idempotency-Key` and increment `runs.data_revision` (except deviation notes).

- **Stable correction identity:** point curations address readings by source cell `(data_source_id, column_name, row_index)`, independent of ingestion generation so overrides survive reprocessing.
- **Point overrides:** point curations (`mark_invalid`, `mark_suspect`, `restore_quality`, `edit_value`) never mutate channel rows. They write `measurement_point_overrides` rows (same-workspace lineage enforced by FK). Keeping overrides separate from channel rows preserves ingestion provenance and lets reprocessing replay curations against a new generation. Readers apply `applied` overrides in `(created_at, id)` order; each non-null field supersedes earlier overrides.
- **Value edit guard:** `edit_value` requires the `measurement_type_id` and `unit` seen in quality review and verifies them under the source lock so a concurrent metric remap cannot misapply a numeric edit.
- **Reversal:** `POST /api/curation/actions/{action_id}/reverse` moves an `applied` curation to `reversed` (the only permitted status transition; `reversed` and `failed` are terminal), links `reversed_by_action_id`, and writes an audit row. Reversals cannot be reversed.
- **Metric remap:** `remap_metric` updates the channel mapping to `manual` + confirmed and triggers source reprocessing without writing point overrides. Reverse applied remaps on the same source column newest first. A reversal returns `409 curation_remap_superseded` if a newer remap still applies or the column's metric, unit, unit resolution, or unit origin differs from the recorded result. Both the API and worker lock the action before the mapping. If the worker finds a conflict after queueing, the job ends with `curation_remap_superseded` without reprocessing or retrying.
- **Samples and assay results:** scientist/admin corrections (`POST /api/samples/{id}/corrections`, `POST /api/assay-results/{id}/corrections`) require a reason, preserve history, and increment `runs.data_revision`.

## Atomic generation replacement and replay

An ingestion worker job transforms a source's retained file into one generation. Tables hold only the current generation rather than keeping older generations or event-sourcing bulk loads. Bulk loads insert millions of readings, and storing current state directly lets PostgreSQL constraints check rows without per-read generation filters:

- **Atomic publish:** a successful reprocess commits the new generation, replays eligible `applied` curations in `(created_at, id)` order, deletes the prior generation, marks prior terminal jobs `superseded`, and increments `runs.data_revision` in one transaction. A failed or crashed attempt rolls back completely, leaving the prior generation intact.
- **Empty reprocess refusal:** a reprocess producing zero curatable readings rolls back before replay with a permanent input error, preserving the prior generation and its curations.
- **Replay outcomes and orphans:** `curation_replay_outcomes` records `replayed` or `orphaned` (with `orphan_reason` and a `curation_orphaned` audit row when a target cell no longer exists in the new generation). Deviation notes do not produce replay rows.
- **Status machines:** `INGESTION_JOB` and `UPLOADED_FILE` transitions (`backend/app/core/ingestion_status.py`) are enforced by database triggers.
