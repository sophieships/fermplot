Database Schema Overview
========================

PostgreSQL 16 with SQLAlchemy 2 models. The diagram below is generated from the models by
``generate_diagram.py`` (eralchemy2) at build time.

.. image:: ../_static/schema-diagram.svg
   :alt: Database Schema Diagram
   :target: ../_static/schema-diagram.svg
   :align: center
   :class: schema-diagram

Table groups
------------

- **Identity and access**: ``users``, ``user_roles``, ``roles``, ``user_sessions``,
  ``access_requests``, ``service_principals``, ``service_principal_roles``,
  ``workspaces``, ``workspace_memberships``.
- **Runs**: ``experiments``, ``runs``, ``run_events``, ``process_phases``, ``run_metrics``.
- **Sources and ingestion**: ``uploaded_files``, ``data_sources``, ``ingestion_jobs``,
  ``corpus_loads``, ``corpus_load_items``.
- **Measurements**: ``measurements_raw`` (immutable parsed cells),
  ``measurements_normalized`` (resolved metric and unit, quality flags), ``measurements``
  (curated read surface), ``samples``, ``assay_results``, ``curation_actions``.
- **Metric catalog**: ``units``, ``measurement_types``, ``metric_revisions``,
  ``metric_hierarchies``, ``metric_mappings``.
- **Analysis**: ``analysis_runs``, ``analysis_results``, ``derived_metrics``.
- **Audit and settings**: ``audit_logs`` (partitioned), ``audit_chain_head``,
  ``system_settings``.

Workspace-owned tables carry a NOT NULL ``workspace_id``; same-workspace lineage is
enforced by composite foreign keys and deferrable constraint triggers.

Schema baseline
---------------

The schema is built by the frozen Alembic baseline ``pre_user_20260827_01``, which
replays ``alembic/baseline/schema.sql`` and ``structural_rows.sql`` exactly as beta ran
them on 2026-08-27, followed by every revision appended since. Models own ordinary
relational objects; the PostgreSQL-only surface (audit partitions, functions, triggers,
column-list foreign keys) lives in the baseline and later revisions. See
``docs/pre-v0-1-migration-policy.md``.
