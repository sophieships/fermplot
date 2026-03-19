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
- **measurements**: Core time-series data with flexible value types

### Key Relationships
```text
units (1) ←--→ (∞) measurement_types ←--→ (∞) measurements
                                            ↑
uploaded_files (1) ←--→ (∞) measurements
```

## Development Workflow

### Adding New Models

1. **Create model** with comprehensive docstring
2. **Generate migration**: `alembic revision --autogenerate -m "description"`
3. **Apply migration**: `alembic upgrade head`
4. **Rebuild docs**: `make html` (or let CI/CD handle it)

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

# Check current schema
psql $DATABASE_URL -c "\dt"

# View recent migrations
cd backend && alembic history
```

For detailed model documentation, see the generated Sphinx docs at `backend/docs/sphinx/_build/html/index.html` after running `make html`.