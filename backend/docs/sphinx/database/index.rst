Database Schema Overview
========================

The FermPlot database is built around a minimal, flexible core schema designed to handle diverse bioprocess measurement types and data formats.

Core Architecture
-----------------

The database consists of four main tables that work together to store and organize bioprocess data:

.. image:: ../_static/schema-diagram.png
   :alt: Database Schema Diagram
   :align: center
   :class: schema-diagram

*Schema diagram will be auto-generated and placed here*

Core Tables
-----------

Units Table
~~~~~~~~~~~

Manages measurement units and unit conversions.

- **Purpose**: Standardize units across measurements
- **Key Features**: Hierarchical unit relationships, conversion factors
- **Example**: °C, %, g/L, hours

Measurement Types Table  
~~~~~~~~~~~~~~~~~~~~~~~

Defines the types of measurements that can be recorded.

- **Purpose**: Categorize and validate measurement data
- **Key Features**: Data type enforcement, validation ranges, metadata schemas
- **Example**: dissolved_oxygen, temperature, biomass_concentration

Uploaded Files Table
~~~~~~~~~~~~~~~~~~~~

Tracks uploaded CSV files and their processing metadata.

- **Purpose**: File lifecycle management and traceability
- **Key Features**: Upload status tracking, processing metadata
- **Example**: experiment_2024_batch_01.csv with processing status

Measurements Table
~~~~~~~~~~~~~~~~~~

Core time-series measurement storage with flexible value types.

- **Purpose**: Store all measurement data with rich metadata
- **Key Features**: Multiple value types, JSONB metadata, time-based indexing
- **Example**: DO reading of 85.3% at 24.5 hours

Relationships
-------------

.. code-block:: text

    units (1) ←--→ (∞) measurement_types
       ↑                    ↓
    conversion           standardization
       ↑                    ↓
    measurements (∞) ←--→ (1) uploaded_files
       ↑
    time-series data

Key Design Principles
---------------------

**Flexible Value Storage**
  Multiple value columns (numeric, text, JSON, binary) support diverse data types

**Rich Metadata**  
  JSONB columns store variable names, units, processing information

**Time Precision**
  Float-based time storage for sub-minute precision

**Scalable Indexing**
  Strategic indexes on time, file, and type columns for fast queries

Migration History
-----------------

The current schema represents a migration from a legacy bioprocess-specific schema to this flexible, minimal design:

- **v0001**: Initial PostgreSQL setup with extensions
- **v0002**: Core minimal schema implementation

See ``backend/alembic/versions/`` for detailed migration history.