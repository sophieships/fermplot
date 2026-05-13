# FermPlot Database Documentation

## Overview

FermPlot uses **PostgreSQL** with **SQLAlchemy ORM** for bioprocess data management. The database schema is automatically documented using **Sphinx Autodoc** to ensure documentation stays current with schema changes.

## Database Technology Stack

- **Database**: PostgreSQL 16 with UUID and JSONB extensions
- **ORM**: SQLAlchemy 2.0+ with declarative models
- **Migrations**: Alembic for schema version control
- **Documentation**: Sphinx with autodoc for model documentation

## Documentation Approach

### Auto-Generated Documentation

Database documentation is generated automatically from SQLAlchemy model docstrings using Sphinx. This ensures documentation never gets out of sync with the actual schema.

**Key principle**: Write comprehensive docstrings in model code, get professional documentation for free.

### Docstring Examples

#### Module-Level Documentation
```python
"""Core domain models for FermPlot bioprocess data management.

This module contains the main SQLAlchemy models that define the FermPlot database schema.
The schema is designed to handle bioprocess time-series data with flexible metadata support.

Key Features:
    * Time-series measurement storage with multiple value types
    * Flexible metadata using JSONB columns  
    * Standardized units and measurement types
"""
```

#### Class-Level Documentation
```python
class Measurement(Base):
    \"\"\"Core time-series measurement data with flexible value types and rich metadata.
    
    The central table for storing all bioprocess measurement data. Designed to handle
    diverse measurement types (numeric, text, JSON, binary) with precise time tracking
    and extensive metadata support.
    
    Example:
        Creating a dissolved oxygen measurement:
        
        >>> measurement = Measurement(
        ...     time_hours=24.5,
        ...     value_numeric=85.3,
        ...     measurement_metadata={
        ...         'variable_name': 'do_percent',
        ...         'variable_display_name': 'DO (%)'
        ...     }
        ... )
    \"\"\"
```

#### Attribute Documentation
```python
time_hours = Column(Float, nullable=False)
\"\"\"Time point in hours since experiment start. Float allows sub-minute precision.\"\"\"

measurement_metadata = Column(JSONB, nullable=True)  
\"\"\"Flexible metadata including variable names, units, sensor info, processing details.\"\"\"
```

## Accessing Documentation

### Generated HTML Documentation
```bash
# Build documentation locally
cd backend/docs/sphinx
make html

# View in browser
open _build/html/index.html
```

### Live API Documentation
```bash
# Start backend server
cd backend && uvicorn app.main:app --reload

# Visit generated database docs (when endpoint is implemented)
open http://localhost:8000/api/docs/database/
```

## Configuration

### Sphinx Configuration
- **Config file**: `backend/docs/sphinx/conf.py`
- **Theme**: sphinx-rtd-theme for professional appearance  
- **Extensions**: autodoc, napoleon, typehints for comprehensive model documentation
- **Build output**: `backend/docs/sphinx/_build/html/`

### Database Connection
```python
# Database URL pattern  
DATABASE_URL = "postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@db:5432/fermplot"

# Migration directory
backend/alembic/versions/
```

## Schema Overview

### Core Tables
- **units**: Measurement units with conversion factors
- **measurement_types**: Standardized measurement categories  
- **uploaded_files**: File upload tracking and metadata
- **ingestion_jobs**: Queue and execution state for upload, reprocess, and
  remap-driven ingestion work, including attempt and latest structured failure
  metadata for worker retries
- **measurements**: Core time-series data with flexible value types
- **measurements_normalized**: Resolved ingestion rows with quality flags and
  nullable metric-version lineage
- **process_phases**: Explicit run intervals anchored by run events, absolute
  timestamps, or relative time bounds for later comparison/analysis alignment
- **analysis_runs**: Persisted analysis executions with method version, input
  query, measurement ids, quality filter, selected variables, warnings, and actor
- **analysis_results**: Scalar, series, and window outputs linked to an
  `AnalysisRun` and optional `MeasurementType`
- **samples**: Offline or at-line sample records with run linkage, sample
  identity, time/source provenance, optional event anchor, and phase label
- **assay_results**: Offline assay result records linked to samples, runs,
  `MeasurementType`, units, metric-version lineage, and optional curated
  `Measurement` materialization
- **curation_actions**: Correction ledger for curated measurement changes and
  metric remaps (`remap_metric` actions reprocess affected data sources)

Metric-version lineage is intentionally narrow in v0.1. New normalized and
curated measurement rows store the `MeasurementType.current_version` used by the
ingestion pass in nullable `measurement_type_version` columns. Existing rows can
remain `NULL`; `MeasurementType` plus `MetricRevision` remains the canonical
metric identity and revision mechanism.

### Read-Path Indexes

The v0.1 read surface relies on bounded, indexed queries rather than loading raw
measurement tables into application memory. Key composite indexes include:

- `measurements(run_id, measurement_type_id, time_hours DESC)` for run data and
  comparison reads by metric identity.
- `measurements(file_id, measurement_type_id, time_hours DESC)` for file-scoped
  measurement reads.
- `measurements(run_id, quality, time_hours DESC)` for quality-filtered run reads.
- `measurements(normalized_measurement_id)` for curated-to-normalized lineage joins.
- `measurements_raw(data_source_id, column_name, row_index)` for bounded metric
  mapping source samples and raw-row aggregate summaries.

### Key Relationships
```text
units (1) ←--→ (∞) measurement_types ←--→ (∞) measurements
                                            ↑
uploaded_files (1) ←--→ (∞) measurements
```

## Development Workflow

### Pre-v0.1 Migration Policy

FermPlot is still before a user-facing v0.1 release, so database workflow should
optimize for schema learning speed while preserving reproducibility from a fresh
database.

Use this policy until the project has real users, irreplaceable staging data, or
a tagged v0.1 schema contract:

- Treat SQLAlchemy models as the current schema source of truth.
- Keep Alembic enabled so deployments and CI can build an empty database
  consistently.
- Prefer a fresh reset, seed, and sample-data reingest for local development
  when stored data can be regenerated.
- Squash noisy experimental migrations into a clean baseline when the migration
  history starts slowing development or review.
- Write careful data-preserving migrations only for state that cannot be
  regenerated, such as durable uploaded source files, curated mappings, manual
  quality flags, identity data, or audit records.
- Before tagging v0.1, cut a fresh baseline migration that represents the
  committed schema for new installs.

After v0.1, or as soon as external users depend on persisted data, switch back to
append-only migrations with explicit backfills and compatibility review for every
schema change.

### Adding New Models

1. **Create model** with comprehensive docstring
2. **Decide migration mode** using the pre-v0.1 policy above
3. **Generate migration when needed**:
   `alembic revision --autogenerate -m "description"`
4. **Apply migration**: `alembic upgrade head`
5. **Rebuild docs**: `make html` (or let CI/CD handle it)

### Documentation Best Practices

- **Always include examples** in class docstrings
- **Document the "why"** not just the "what" 
- **Use standard Sphinx formats** for consistency
- **Include usage patterns** for complex relationships
- **Update docstrings when models change**

## Quick Commands

```bash
# Build documentation
cd backend/docs/sphinx && make html

# Run migrations  
cd backend && alembic upgrade head

# Reset a disposable development database
cd backend && alembic downgrade base && alembic upgrade head

# Check current schema
psql $DATABASE_URL -c "\dt"

# View recent migrations
cd backend && alembic history
```

For detailed model documentation, see the generated Sphinx docs at `backend/docs/sphinx/_build/html/index.html` after running `make html`.
