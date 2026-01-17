# Domain Contract (Phase 0)

Purpose: define the core entities and semantics so later phases can build without
data migrations or interpretation drift.

## Definitions

Experiment:
- A design or campaign umbrella that groups runs with a common objective.
- Examples: DOE matrix, clone selection campaign, process development study.
- Optional for MVP, but recommended for scale.

Run:
- A single bioreactor vessel execution (per vessel, per batch).
- The primary unit of analysis and traceability.
- Anchors time, events, and all measurements.

RunEvent:
- A timestamped operational or scientific event tied to a Run.
- Examples: inoculation, induction, feed start, harvest, alarm, deviation note.

DataSource:
- The provenance link between a Run and any incoming data (file, instrument,
  historian export, LIMS extract).
- Holds checksum and ingest metadata.

Measurement (curated):
- Canonical time-series data linked to Run and Metric.

MeasurementRaw (staged):
- Raw parsed values with raw timestamp and column context, used for replay.

Metric:
- Canonical definition of a measurement variable, with qualifiers and units.

## Recommended Semantics (Default)

Decision:
- Use Experiment parent + Run child, with nullable `experiment_id` for MVP so
  Runs can exist without a parent Experiment.

Run:
- Represents one vessel execution from run start to run end.
- Includes online sensor data and offline assay results.
- Can contain multiple DataSources (controller export + LIMS upload).

Experiment:
- Groups Runs that share a design intent or common protocol.
- Does not replace Run; it adds structure.

## Run Lifecycle (Proposed)

States:
- draft -> running -> completed -> archived

Transitions:
- draft -> running: set run_start_ts_utc
- running -> completed: set run_end_ts_utc
- completed -> archived: optional administrative action

## Run Start and End Rules

Proposed defaults:
- Run start: inoculation time if available, else first trusted measurement.
- Run end: harvest time if available, else last trusted measurement.

Run time anchors should be explicit, not inferred silently:
- run_start_ts_utc
- run_end_ts_utc (optional)
- anchor events (inoculation, induction, feed start)

## Required Run Metadata (MVP)

Required:
- name (human-readable identifier)
- status (draft/running/completed/archived)
- run_start_ts_utc (when running)
- timezone (IANA string)

Strongly recommended:
- strain/clone
- media/feed lot identifiers
- working volume
- bioreactor model or system
- setpoint recipe reference (pH, DO, temp, agitation)
- operator or owner
- objective/notes

## Optional Run Metadata (Future)

- seed train lineage
- deviations and CAPA references
- batch release outcomes
- CIP/SIP cycles
- equipment usage logs

## Entity Relationships (Simplified)

Experiment 1 -> N Run
Run 1 -> N DataSource
Run 1 -> N RunEvent
Run 1 -> N MeasurementRaw
Run 1 -> N Measurement (curated)
Metric 1 -> N Measurement

## Current State Mapping

Existing UploadedFile records should be treated as DataSources.
For migration:
- Create a Run per UploadedFile when no Run exists.
- Link the UploadedFile as a DataSource to that Run.

## Admin-First Assumption

All actions in Phase 0 are performed by an admin role. Auditability is still
required; role-based access is deferred.
