# Time Model Specification (Phase 0)

Purpose: define how time is stored, sourced, and aligned for traceability and
multi-run comparison.

## Principles

1) Absolute time is primary.
2) Relative time is derived for comparison.
3) Time source and provenance are always recorded.

## Required Fields

- ts_utc: ISO timestamp in UTC (authoritative measurement time).
- timezone: IANA timezone string from source data.
- time_source: enum indicating authority (controller, historian, export, manual).
- ts_raw: raw timestamp string as seen in source data (for audit).

Optional:
- ts_local: local time if provided by source.
- time_offset_seconds: applied offset if drift correction is used.

Legacy data policy:
- If only relative `time_hours` exists, set `ts_utc` to NULL and preserve
  `time_hours` as the authoritative relative time.

## Time Source Precedence

Default precedence:
1) Controller time (inline system)
2) Historian time
3) File export time
4) Manual entry time

If multiple sources exist:
- Record all available timestamps.
- Choose ts_utc using precedence order.
- Preserve the chosen source in time_source.
- Record any offset applied to reconcile drift.

## Clock Drift and DST Handling

Drift handling:
- If drift is detected, store offset and reconciliation rule in metadata.
- Do not overwrite raw timestamps; only record corrections.

DST handling:
- Always store timezone.
- Convert to UTC using timezone rules at time of ingestion.
- If ambiguous (DST transition), flag and log the ambiguity.

## Measurement Time vs Event Time

Measurement time:
- Timestamp of the measurement value (sensor or assay).

Event time:
- Timestamp of operational events (inoculation, feed start, etc).

Events should not be inferred from measurements unless explicitly requested.

## Relative Time and Anchors

Relative time (t=0) can be derived from:
- run_start_ts_utc (default)
- inoculation event time
- induction event time
- feed start event time
- first valid measurement time

Rules:
- The anchor must be explicit and stored as a RunEvent.
- Derived time is computed at query time or stored as a derived field.

## Query Alignment Modes

Supported alignment modes (future API):
- absolute: align by ts_utc
- run_start: align by run_start_ts_utc
- event_anchor: align by selected RunEvent type

## Required Documentation Outputs

This spec should be referenced by:
- Ingestion pipeline rules.
- Multi-run analytics endpoints.
- UI alignment controls.
