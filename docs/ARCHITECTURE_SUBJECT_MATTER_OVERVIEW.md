# FermPlot Architecture Overview for Subject-Matter Review

Date: 2026-01-15
Audience: bioprocess engineering and lab operations subject-matter experts.
Purpose: summarize existing technology, current capabilities, and the functional
needs of the target application to inform architecture decisions.

## Executive Summary

FermPlot is a bioprocess data analysis platform built on a modern web stack
(Next.js frontend, FastAPI backend, PostgreSQL database). It already ingests
multi-frequency CSVs, resolves metrics, and provides analytics visualizations.
To reach the target application (multi-run analytics, traceability, and lab
operational fidelity), the architecture must add explicit Run/Experiment domain
models, preserve absolute timestamps, and formalize a staged ingestion pipeline
with provenance, validation, and unit normalization.

## Existing Technology Stack (Current)

Frontend:
- Framework: Next.js 15 (App Router), React 19, TypeScript (strict).
- UI: shadcn/ui + Tailwind CSS.
- Visualization: Apache ECharts, AG-Grid.
- Data validation: Zod schemas for API responses.
- Error boundaries and themed UI.

Backend:
- Framework: FastAPI (Python 3.13+).
- Data processing: pandas, numpy, scipy.
- ORM/database: SQLAlchemy + PostgreSQL.
- CSV ingestion: multi-frequency parsing with unit extraction.
- Metrics: fuzzy resolution + metric library with aliases.

Infrastructure:
- Docker-based local/dev/prod configurations.
- Sphinx-based database documentation.

## What the System Already Does (Observed Capabilities)

Data ingestion and parsing:
- Accepts CSV uploads.
- Identifies multiple time columns (mixed sampling rates).
- Parses numeric values, extracts units from headers.

Metrics:
- Resolves columns to canonical metrics using a library of known metrics.
- Supports aliases and fuzzy matching.
- Can auto-create new metrics when unknown.

Storage and retrieval:
- Stores measurements in PostgreSQL.
- Provides API endpoints for raw and interpolated data.

Analytics:
- Computes growth rate, yield, and peak detection.
- Visualizes time-series data in the frontend.

## Why the Architecture Must Evolve

The current model is file-centric and relative-time oriented. That works for
single-run visualizations, but it is not enough for:
- Cross-run alignment and traceability.
- Regulatory or lab QA traceability.
- Consistent, auditable metric resolution and unit normalization.
- Multi-run analytics at scale.

## Target Functional Application (What It Must Support)

### 1) Run and Experiment-Centric Data Model

The platform must treat a Run (and optionally Experiment) as the primary
organizational unit, not just an uploaded file.

Required capabilities:
- Run metadata (name, objective, owner, status).
- Experiment grouping (optional, but expected in lab workflows).
- Equipment linkage (bioreactor, instrument, sensor context).
- Event annotations (phase changes, feed start, induction, alarms).

### 2) Absolute Time + Relative Views

Required for traceability and comparison:
- Absolute timestamps stored in UTC.
- Original timezone captured for provenance.
- Relative time derived for comparison (e.g., t=0 at run start or event anchor).

### 3) Staged Ingestion Pipeline (Provenance)

Target pipeline stages:
1) Intake: store raw files with checksum.
2) Parse: extract raw rows and columns.
3) Normalize: resolve metric codes and unit semantics.
4) Validate: apply ranges and data-quality rules.
5) Curate: store canonical measurements.
6) Analyze: compute derived metrics and summaries.

Outcomes:
- Reproducibility and audit trails.
- Ability to reprocess with improved mappings or rules.

### 4) Metric Library and Unit Normalization

The metric library must support:
- Canonical names, aliases, and review workflows.
- Explicit unit conversions and standard units.
- Validation ranges and measurement rules.

### 5) Multi-Run Comparison and Analytics

Required functionality:
- Bulk data retrieval for 20+ runs.
- Alignment by absolute time or event anchors.
- Grid (small multiples) and overlay views.
- Derived metrics for comparison (growth rate, yield, peaks).

### 6) Governance and Operational Readiness

Target needs:
- Access control (role-based).
- Audit logs for edits and metric approvals.
- Data lineage and provenance for compliance.

## Key Architectural Decision Points

These decisions will shape the architecture:

1) Run vs Experiment model:
   - Single Run entity with experiment metadata, or parent Experiment + child Run.
2) Raw data storage scope:
   - Store only uploaded files, or store normalized raw rows for auditability.
3) Alignment anchors:
   - Which event markers are required (run start, feed start, phase transitions).
4) Unit normalization:
   - Central conversion service vs per-metric conversion rules.
5) Analysis persistence:
   - Compute on demand vs store derived metrics with versioning.

## Architecture Implications for Subject-Matter Experts

Why it matters to lab operations:
- Run/Experiment modeling reflects how labs structure work.
- Absolute timestamps preserve traceability needed for QA or tech transfer.
- Event markers enable meaningful alignment (e.g., compare post-induction behavior).
- Unit normalization prevents misinterpretation across instruments or sites.
- Provenance supports reruns, audits, and reproducible analysis.

## Summary: What the Final App Needs

To reach the target application, FermPlot needs:
- A Run/Experiment-centric data model.
- Absolute timestamps with relative alignment for comparison.
- A formal ingestion pipeline with staging and provenance.
- A richer metric library with unit rules and review workflows.
- Multi-run analytics that scale to dozens of runs.
- Governance and audit readiness for lab and manufacturing use cases.

This document is intended to ground architecture discussions in lab realities
and highlight which platform investments are critical for scientific validity
and operational adoption.
