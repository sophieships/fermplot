# Architecture assessment, 2026-10-24

Measured on the repository at `ec08db56` (the base of the run slice) and on the slice
branch that merged as PR #1485; the branch head measured is named in each row or file. Alpha, the only deployment, was read through a
read-only session on 2026-10-23 and 2026-10-24; no write reached it. Alpha holds synthetic
data only.

## Assumptions behind the decisions, each with its measurement

An **assumption** is a claim an ADR depends on. Each one was measured on the run slice, the
first set of changes that follows the ADRs.

| assumption | how it was measured | result |
|---|---|---|
| Moving writers onto the runner changes no scientific output | golden tests: `test_golden_exports`, scientific methods, retained execution, `series-data.json`, publication HTML; the OpenAPI snapshot | all unchanged except `openapi.json`, which gained the receipt responses of the five run writers |
| The move adds no wrong-way import | import-linter ignore count at base and head; dependency-cruiser | 50 and 50; 13 contracts kept, 0 broken; 0 frontend violations |
| The curated condition column is safe on alpha's data | `alembic upgrade` on a restored copy of alpha | see `2026-10-24-alpha-copy-upgrade.md` |
| Handlers kept their tests when they moved | mutation testing with mutmut on the run routes and handlers, before and after | see `2026-10-24-mutation-scores-run-slice.md` |
| Frontend logic moved into hooks took its tests with it | mutation testing with Stryker on the runs hooks, components and endpoint module | see the same file |
| The new tree is discoverable to a cold agent | one fresh agent per arm answers the same question | see `2026-10-24-cold-agent-benchmark.md` |
| The condition column costs tests, not behaviour | the backend suite at `3c6170f9`, the slice head | 1,467 integration and 3,702 unit tests pass; ten test files changed to state NaN conditions and two were added; migration tests that seed a historical schema through the ORM needed Core inserts and a deferred column |

Not measured: `pg_stat_statements` is not installed on alpha and was not enabled. The
per-row cost of the loader on the product writers (ADR-0007) waits for `make ci-scale`
after that change.

## Counts from alpha that the ADRs cite

Five weeks of alpha, read 2026-10-23.

| count | value |
|---|---|
| runs | 541, all `completed`; 540 written by the corpus loader with no lifecycle audit row |
| curated measurements | 4,750,286, every one finite |
| audit rows | 3,580; 12 gaps in the id sequence; 0 run status transitions observable |
| run audit updates that were response-job scalar publications | 1,110 of 1,116 |
| command receipts | 204, p50 well under one second |
| write routes on the older shape, with an audit row and no receipt | 48 routes, 2,200 audit rows |
| operations on the workspace runner | 36 |
| assay results | 71,745, all on a time-series acquisition instead of an assay acquisition |
| acquisitions | 13,016, all `recorded`; 0 assay acquisitions |
| in-place updates of `measurements_normalized.norm_metadata` by the unit-evidence restamp | 1.59 million |
| curation actions | 0 |
| platform writes | 39 metric updates, 1 unit, 2 rate units, 3 access reviews |
| schema | 105 tables, 7 of them monthly audit-log partitions; 98 functions, 184 triggers, 303 CHECK constraints |

## The 73 data invariants, checked on alpha

An **invariant** is a rule the data must always keep. A **probe** is a read-only SQL query
that counts the rows breaking one invariant; zero is the expected answer. **Enforced** says
what keeps the rule today: `db` means a constraint, unique index or trigger in PostgreSQL;
`app` means application code only; `none` means nothing does. The probe SQL was not
committed; each row states the rule in words so it can be asked again. Rows that say
"experiment" mean a study; `experiments` is the table name.

Two probes found violations. A4 is the assay lineage fault ADR-0007 addresses. AU7 is the
audit id gaps ADR-0009 addresses.

| code | invariant | enforced | where | violations |
|---|---|---|---|---|
| W1 | A run belongs to an existing workspace | db | workspace-ownership.md: direct owner; runs_workspace_id_fkey | 0 |
| W2 | A run's experiment is in the run's workspace | db | workspace-ownership.md; runs_experiment_id_fkey (composite) | 0 |
| W3 | A data source is in the workspace of its run and of its upload | db | workspace-ownership.md; composite FKs on data_sources | 0 |
| W4 | A curated measurement is in the workspace of its run | db | workspace-ownership.md; measurements composite FK | 0 |
| W5 | A curated measurement's ingestion job belongs to a source in the same run and workspace | db | trigger trg_measurements_curated_lineage | 0 |
| W6 | A curated measurement's acquisition belongs to the same run and workspace | db | trigger trg_curated_acquisition; workspace-ownership acquisition amendment | 0 |
| W7 | Workspace status is active, archived or quarantined | db | chk_workspaces_status | 0 |
| W8 | A membership names exactly one principal: a user or a service principal | db | chk_workspace_memberships_one_principal | 0 |
| W9 | An audit row about a workspace-owned target carries that workspace | none | workspace-ownership.md: AuditLog nullable owner; no check | 0 |
| W10 | A command receipt's experiment references are in the receipt's workspace | db | composite FK on command_receipt_experiments | 0 |
| M1 | Every curated row descends from one normalized row that descends from one raw row | db | measurement-rw.md; FKs plus lineage triggers | 0 |
| M2 | A curated row and its normalized row share job, source-run and acquisition | db | trigger fermplot_check_curated_measurement_lineage | 0 |
| M3 | A normalized row and its raw row share job, source, acquisition and segment | db | trigger trg_measurements_normalized_lineage | 0 |
| M4 | Quality is good, suspect or bad on curated, normalized and assay rows | db | measurement-rw.md quality vocabulary; CHECKs | 0 |
| M5 | No measurement value or time is infinite | db | 0006 not_infinite CHECKs | 0 |
| M6 | One curated observation per generation, acquisition, metric and instant | db | source-interpretation.md duplicate timestamp amendment; uq_measurements_generation_acquisition_metric_instant | 0 |
| M7 | A data source has one canonical generation: all its curated rows share one completed ingestion job | app | ingestion-worker.md replay and visibility; pipeline replaces the generation | 0 |
| M8 | A timestamp-shaped curated row's time_hours equals (ts_utc - run origin)/3600 | app | source-interpretation.md run time origin; projection in app code | 0 |
| M9 | A run's origin timestamp and origin kind are both set or both null | db | chk_runs_origin_coherent | 0 |
| M10 | A run with timestamp-shaped curated rows has a declared origin | app | source-interpretation.md run time origin | 0 |
| M11 | A run with curated rows has data_revision of at least one | app | run-data.md run data revision amendment | 0 |
| M12 | validation_flags on a normalized row has the shared {rule,severity,message,params} shape | db | measurement-rw.md shared flag shape; CHECK fermplot_validation_flags_are_valid | 0 |
| M13 | A curated row carries exactly one of numeric, text, json or binary value | db | CHECK on measurements value columns | 0 |
| M14 | Every normalized row records its unit evidence | app | scientific-unit-evidence.md; record_normalization_unit_evidence | 0 |
| M15 | A curated row and its normalized row name the same metric and metric version | app | metric-identity.md series identity; curate step copies identity | 0 |
| M16 | A normalized row's metric mapping belongs to its data source and names its metric | db | trigger fermplot_keep_normalized_mapping_identity; FK | 0 |
| M17 | A finite value condition means a numeric value is present, and only then | db | 0046 chk_*_value_condition_numeric | 0 |
| M18 | A curated row with an acquisition has a run and an observation origin | db | chk on measurements acquisition columns | 0 |
| M19 | Acquisition and segment are set together on raw and normalized rows | db | chk_measurements_raw_acquisition_pair, chk_measurements_normalized_acquisition_pair | 0 |
| M20 | A raw row is unique per generation, row index and column | db | uq_measurements_raw_generation_row | 0 |
| A1 | A segment's acquisition, run and workspace agree | db | trigger trg_segment_acquisition; composite FKs | 0 |
| A2 | A segment's data source belongs to the segment's run | db | composite FK uq_data_sources_id_run_workspace | 0 |
| A3 | A raw measurement sits on a timeseries acquisition through a parser-column segment | db | 0017 raw trigger: segment channel_kind = parser_column; segment trigger: parser_column only on a timeseries source | 0 |
| A4 | An assay result sits on an assay acquisition through an assay_results segment | none | source-interpretation.md:262-266; acquisitions.py:209 creates assay acquisitions; no trigger on assay_results checks the segment kind | 71745 |
| J1 | Ingestion job status is in the closed vocabulary | db | chk_ingestion_jobs_status | 0 |
| J2 | Lease fields are present only together and only while running | db | chk_ingestion_jobs_lease_fields_together; trigger trg_ingestion_jobs_lease_requires_running | 0 |
| J3 | At most one pending or running job per data source | db | uq_ingestion_jobs_active_source | 0 |
| J4 | A terminal job has a completion time | db | chk_ingestion_jobs_terminal_completed_at | 0 |
| J5 | A completed source generation has curated rows or a recorded empty outcome | app | ingestion-worker.md empty initial ingestion amendment | 0 |
| R1 | Run status is draft, running, completed or archived | none | core/run_status.py RunStatus (since #1442); no CHECK on runs.status | 0 |
| R2 | A run's experiment home agrees with its open binding interval | db | study-planning.md execution binding; triggers trg_runs_home_binding, trg_binding_intervals_correspondence | 0 |
| R3 | A unit's current run is the run of its open binding, and vice versa | db | trigger trg_design_units_binding_correspondence | 0 |
| R4 | At most one open binding per run and per unit | db | uq_experiment_unit_bindings_open_run / _open_unit | 0 |
| R5 | Experiment status is in the lifecycle vocabulary and legacy carries its original status | db | chk_experiments_status, chk_experiments_legacy_status | 0 |
| R6 | An experiment's record revision is at least its context revision | app | conventions.md revision table: every context change also advances record_revision | 0 |
| R7 | An experiment has at most record_revision authored changes | app | study-planning.md: a changed edit advances record_revision once and retains one change | 0 |
| R8 | A receipt whose result is an experiment has exactly one experiment reference row | db | trigger trg_command_receipts_experiments (deferred) | 0 |
| R9 | A receipt is unique per workspace, principal, operation and idempotency key | db | uq_command_receipts_scope_key | 0 |
| R10 | A receipt records a 2xx status | db | chk_command_receipts_status_code | 0 |
| R11 | An experiment's current context revision equals the last receipt's recorded context revision | app | study-planning.md receipts record result revisions | 0 |
| S1 | An assay result belongs to the run of its sample and its source | db | trigger trg_assay_results_run_lineage | 0 |
| S2 | An assay's projected curated measurement belongs to the same run and metric | db | trigger trg_assay_results_run_lineage (measurement link) | 0 |
| S3 | A sample with an absolute time and a run origin has the derived elapsed hours | app | 0033 sample_timestamp_hours; run-origin projection | 0 |
| S4 | A sample code is unique within its run | db | uq_samples_run_code | 0 |
| P1 | A phase's anchor events belong to the phase's run | db | trigger trg_process_phases_event_run | 0 |
| P2 | A phase ends no earlier than it starts | db | chk_process_phases_time_order, chk_process_phases_ts_order | 0 |
| P3 | A phase's hours agree with its anchor events under the run origin | app | run-origin projection of phases | 0 |
| AU1 | Each audit row's prev_hash is the row_hash of the row before it | db | trigger audit_log_hash_chain | 0 |
| AU2 | Each audit row's hash recomputes from its fields (UTC session) | db | audit_log_compute_hash_v2; runbook: verify in UTC | 0 |
| AU3 | The chain head names the newest audit row and its hash | db | trigger audit_log_hash_chain updates audit_chain_head | 0 |
| AU4 | An audit idempotency key is used by one audit row and is registered in the key table | db | 0004 audit_idempotency_keys; unique keys | 0 |
| AU5 | Audit action and target type are in the closed vocabularies | db | audit_logs_action_check, audit_logs_target_type_check | 0 |
| AU6 | Every authored experiment change points at an audit row | db | experiment_changes.audit_log_id NOT NULL FK | 0 |
| AU7 | Audit ids are contiguous (no row was removed) | none | append-only ledger; sequence gaps from rolled-back inserts are indistinguishable | 12 |
| C1 | Metric codes and unit symbols are unique | db | uq on measurement_types.code, units.symbol | 0 |
| C2 | A base unit converts to itself with factor 1 and offset 0 | app | metric-identity.md exact conversion ratio amendment | 0 |
| C3 | A metric's current version is at least its highest revision | app | metric revisions; 0043 note | 0 |
| C4 | A curated row names a metric version that the catalogue has recorded | app | scientific readiness: version must exist | 0 |
| RT1 | A retained analysis execution has exactly one result | db | retained-scientific-inputs.md; trigger retained_execution_result | 0 |
| RT2 | A succeeded response job has a result pointer and a succeeded attempt | db | scientific-response-jobs.md; trigger trg_experiment_response_results_guard | 0 |
| RT3 | Reserved storage never exceeds the workspace allowance | db | retained-scientific-inputs.md; triggers guard_scientific_budget | 0 |
| D1 | A run holds one data source per content and interpretation | db | source-interpretation.md; ix_data_sources_run_checksum_interpretation | 0 |
| D2 | A data source's interpretation is immutable once rows exist | db | trigger fermplot_data_source_interpretation_immutable | 0 |
