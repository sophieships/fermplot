# Bioprocess Data Application - Data Model Design & Implementation Guide

Note: This is a design reference oriented toward PostgreSQL features. The current backend uses SQLite via SQLAlchemy; adapt DDL examples accordingly when implementing.

## Executive Summary

This document presents four distinct data modeling approaches for a bioprocess engineering data application, analyzes their trade-offs, and provides detailed implementation guidance for the selected approach. The application captures data from laboratory experiments, bioreactors, analytical instruments, and process monitoring systems.

## Domain Analysis

### Core Entities & Concepts
- **Experiments**: Discrete bioprocess runs with specific objectives
- **Bioreactors**: Vessels where biological processes occur
- **Instruments**: Analytical equipment (HPLC, mass spec, pH meters, etc.)
- **Samples**: Physical specimens collected during experiments
- **Measurements**: Quantitative data points from instruments
- **Process Parameters**: Controlled variables (temperature, pH, dissolved oxygen)
- **Time Series Data**: Continuous monitoring data streams
- **Batch Records**: Complete documentation of production runs

### Data Characteristics
- **High Volume**: Continuous sensor data (seconds/minutes intervals)
- **Mixed Types**: Numeric, text, binary (chromatograms, spectra)
- **Temporal**: Time-stamped with precise chronology requirements
- **Hierarchical**: Experiments → Runs → Samples → Measurements
- **Regulatory**: FDA/GMP compliance requirements for traceability
- **Versioned**: Protocol changes, instrument calibrations

## Data Model Approaches

### Approach 1: Traditional Normalized Relational Model

#### Description
Classic 3NF normalized approach with separate tables for each entity type, emphasizing data integrity and minimizing redundancy.

#### Schema Structure
```sql
-- Core entities with strong foreign key relationships
Experiments → Runs → Samples → Measurements
Instruments → InstrumentTypes → Calibrations
Users → Roles → Permissions
```

#### Advantages
- **Data Integrity**: Strong referential integrity with foreign keys
- **Storage Efficiency**: Minimal redundancy through normalization
- **Query Consistency**: Predictable join patterns for complex queries
- **Maintenance**: Easy to understand and maintain for traditional SQL developers
- **ACID Compliance**: Full transactional guarantees for critical operations
- **Reporting**: Excellent for analytical queries and business intelligence

#### Disadvantages
- **Performance**: Complex joins for time-series queries can be slow
- **Scalability**: Difficult to partition time-series data across tables
- **Flexibility**: Schema changes require migrations for new measurement types
- **Development Speed**: Verbose queries for simple operations
- **Impedance Mismatch**: Object-relational mapping complexity

#### Best Use Cases
- Regulatory environments requiring strict data integrity
- Applications with stable, well-defined measurement types
- Strong reporting and analytics requirements
- Teams experienced with traditional RDBMS patterns

---

### Approach 2: Event Sourcing with Time-Series Optimization

#### Description
Events-first architecture where all changes are stored as immutable events, with materialized views for current state and optimized time-series storage.

#### Schema Structure
```sql
-- Event log as source of truth
Events (id, aggregate_id, event_type, payload, timestamp)
-- Materialized views for current state
ExperimentSnapshots, InstrumentSnapshots
-- Optimized time-series tables
TimeSeriesData (partitioned by time + instrument)
```

#### Advantages
- **Auditability**: Complete history of all changes for regulatory compliance
- **Temporal Queries**: Natural support for "state at time T" queries
- **Scalability**: Time-based partitioning for massive datasets
- **Flexibility**: Easy to add new event types without schema changes
- **Debugging**: Full reconstruction of any historical state
- **Integration**: Natural fit for event-driven architectures

#### Disadvantages
- **Complexity**: Requires sophisticated event handling and replay logic
- **Storage Overhead**: Events + snapshots require more storage
- **Learning Curve**: Non-standard approach for most developers
- **Query Complexity**: Simple current-state queries become more complex
- **Eventual Consistency**: Snapshot updates may lag behind events

#### Best Use Cases
- High-compliance environments requiring full audit trails
- Systems with frequent schema evolution
- Applications requiring temporal analysis and time-travel queries
- Event-driven microservices architectures

---

### Approach 3: Hybrid Document-Relational Model

#### Description
Combines relational structure for core entities with document storage (JSON columns) for flexible measurement data and metadata.

#### Schema Structure
```sql
-- Relational core
Experiments, Instruments, Users (traditional tables)
-- Document storage for flexible data
Measurements (JSON payload column)
SampleMetadata (JSON attributes column)
ExperimentProtocols (JSON configuration column)
```

#### Advantages
- **Flexibility**: Schema-less measurement data accommodates diverse instruments
- **Development Speed**: Rapid prototyping without schema migrations
- **Rich Queries**: JSON path queries for complex measurement filtering
- **Gradual Evolution**: Can extract frequently-queried JSON fields to columns
- **Modern SQL**: Leverages advanced JSON capabilities in modern databases
- **Indexing**: JSON path indexes for performance on nested queries

#### Disadvantages
- **Performance**: JSON queries generally slower than columnar access
- **Type Safety**: Less compile-time checking for measurement structures
- **Storage Efficiency**: JSON overhead compared to native types
- **Tooling**: Limited BI tool support for nested JSON analysis
- **Data Quality**: Harder to enforce constraints on flexible schemas

#### Best Use Cases
- Rapid development environments with evolving requirements
- Diverse instrument types with varying data structures
- Applications requiring flexible metadata capture
- Teams comfortable with NoSQL concepts

---

### Approach 4: Domain-Driven Design with Bounded Contexts

#### Description
Separate schemas for distinct bounded contexts (Lab Operations, Quality Control, Process Engineering) with well-defined integration points.

#### Schema Structure
```sql
-- Lab Operations Context
lab_experiments, lab_samples, lab_measurements
-- Quality Control Context  
qc_tests, qc_specifications, qc_results
-- Process Engineering Context
process_runs, process_parameters, process_control
-- Shared Kernel
shared_instruments, shared_users, shared_units
```

#### Advantages
- **Team Autonomy**: Independent development and deployment per context
- **Domain Alignment**: Schema reflects business organization and workflows
- **Technology Diversity**: Different contexts can use optimal storage approaches
- **Scalability**: Independent scaling and optimization per domain
- **Maintenance**: Clear ownership and responsibility boundaries
- **Evolution**: Contexts can evolve independently without breaking others

#### Disadvantages
- **Cross-Context Queries**: Complex joins across bounded contexts
- **Data Duplication**: Some entities may exist in multiple contexts
- **Integration Complexity**: Requires sophisticated synchronization mechanisms
- **Development Overhead**: Multiple schemas and databases to maintain
- **Consistency**: Eventual consistency challenges across contexts

#### Best Use Cases
- Large teams with distinct domain expertise
- Organizations with separate lab, QC, and engineering departments
- Applications requiring independent scaling per functional area
- Microservices architectures with domain alignment

## Recommended Approach: Enhanced Normalized Model with Time-Series Optimization

After analyzing the trade-offs, I recommend **Approach 1 (Traditional Normalized)** enhanced with time-series optimizations. This provides the best balance of:
- Regulatory compliance through strong data integrity
- Performance for both transactional and analytical workloads  
- Maintainability for full-stack development teams
- Scalability through targeted optimizations

### Key Enhancements
1. **Partitioned Time-Series Tables**: Separate high-frequency data with time-based partitioning
2. **JSON Flexibility**: Strategic use of JSON columns for instrument-specific metadata
3. **Materialized Views**: Pre-computed aggregations for common queries
4. **Audit Logging**: Trigger-based change tracking for compliance

## Database Implementation

### Core Schema Design

```sql
-- ================================
-- REFERENCE DATA TABLES
-- ================================

CREATE TABLE units (
    id INTEGER PRIMARY KEY,
    symbol TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    unit_type TEXT NOT NULL, -- 'mass', 'volume', 'temperature', etc.
    conversion_factor REAL, -- to base unit
    base_unit_id INTEGER REFERENCES units(id),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE measurement_types (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE, -- 'pH', 'DO', 'temp', 'glucose_conc'
    name TEXT NOT NULL,
    description TEXT,
    default_unit_id INTEGER REFERENCES units(id),
    data_type TEXT NOT NULL DEFAULT 'numeric', -- 'numeric', 'text', 'binary'
    valid_range_min REAL,
    valid_range_max REAL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE instrument_types (
    id INTEGER PRIMARY KEY,
    manufacturer TEXT NOT NULL,
    model TEXT NOT NULL,
    category TEXT NOT NULL, -- 'bioreactor', 'hplc', 'mass_spec', 'ph_meter'
    capabilities TEXT, -- JSON array of measurement_type codes
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(manufacturer, model)
);

-- ================================
-- ORGANIZATIONAL ENTITIES
-- ================================

CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL UNIQUE,
    first_name TEXT NOT NULL,
    last_name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'operator', -- 'admin', 'scientist', 'operator', 'viewer'
    is_active BOOLEAN NOT NULL DEFAULT true,
    last_login TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE facilities (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    location TEXT NOT NULL,
    facility_type TEXT NOT NULL, -- 'lab', 'pilot_plant', 'production'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ================================
-- INSTRUMENT MANAGEMENT
-- ================================

CREATE TABLE instruments (
    id INTEGER PRIMARY KEY,
    serial_number TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    instrument_type_id INTEGER NOT NULL REFERENCES instrument_types(id),
    facility_id INTEGER NOT NULL REFERENCES facilities(id),
    location_detail TEXT, -- "Lab A, Bench 3"
    status TEXT NOT NULL DEFAULT 'active', -- 'active', 'maintenance', 'retired'
    installation_date DATE,
    last_calibration_date DATE,
    calibration_due_date DATE,
    maintenance_schedule TEXT, -- JSON object
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE instrument_calibrations (
    id INTEGER PRIMARY KEY,
    instrument_id INTEGER NOT NULL REFERENCES instruments(id),
    calibrated_by INTEGER NOT NULL REFERENCES users(id),
    calibration_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    calibration_type TEXT NOT NULL, -- 'routine', 'after_maintenance', 'verification'
    reference_standards TEXT, -- JSON array of standard references
    calibration_data TEXT, -- JSON object with calibration curves, etc.
    next_calibration_due DATE,
    notes TEXT,
    is_valid BOOLEAN NOT NULL DEFAULT true
);

-- ================================
-- EXPERIMENTAL FRAMEWORK
-- ================================

CREATE TABLE projects (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    project_code TEXT UNIQUE,
    principal_investigator_id INTEGER NOT NULL REFERENCES users(id),
    start_date DATE,
    end_date DATE,
    status TEXT NOT NULL DEFAULT 'active', -- 'planning', 'active', 'completed', 'cancelled'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE experiments (
    id INTEGER PRIMARY KEY,
    experiment_id TEXT NOT NULL UNIQUE, -- Human-readable ID like "EXP-2024-001"
    name TEXT NOT NULL,
    description TEXT,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    protocol_version TEXT,
    protocol_document TEXT, -- JSON object or file reference
    objective TEXT,
    hypothesis TEXT,
    planned_start_date TIMESTAMP,
    actual_start_date TIMESTAMP,
    planned_end_date TIMESTAMP,
    actual_end_date TIMESTAMP,
    status TEXT NOT NULL DEFAULT 'planned', -- 'planned', 'running', 'completed', 'failed', 'cancelled'
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE experiment_runs (
    id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL, -- "EXP-2024-001-R01"
    experiment_id INTEGER NOT NULL REFERENCES experiments(id),
    bioreactor_id INTEGER REFERENCES instruments(id), -- if applicable
    operator_id INTEGER NOT NULL REFERENCES users(id),
    start_time TIMESTAMP NOT NULL,
    end_time TIMESTAMP,
    run_conditions TEXT, -- JSON object with initial conditions
    status TEXT NOT NULL DEFAULT 'running', -- 'running', 'completed', 'failed', 'aborted'
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(experiment_id, run_id)
);

-- ================================
-- SAMPLE MANAGEMENT
-- ================================

CREATE TABLE samples (
    id INTEGER PRIMARY KEY,
    sample_id TEXT NOT NULL UNIQUE, -- "EXP-2024-001-R01-S001"
    experiment_run_id INTEGER NOT NULL REFERENCES experiment_runs(id),
    sample_type TEXT NOT NULL, -- 'culture', 'supernatant', 'cell_pellet', 'feed'
    collection_time TIMESTAMP NOT NULL,
    collected_by INTEGER NOT NULL REFERENCES users(id),
    collection_method TEXT,
    volume_collected REAL,
    volume_unit_id INTEGER REFERENCES units(id),
    storage_location TEXT,
    storage_conditions TEXT, -- "4°C", "-80°C", etc.
    parent_sample_id INTEGER REFERENCES samples(id), -- for derived samples
    notes TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE sample_preparations (
    id INTEGER PRIMARY KEY,
    sample_id INTEGER NOT NULL REFERENCES samples(id),
    preparation_type TEXT NOT NULL, -- 'dilution', 'filtration', 'extraction'
    preparation_method TEXT,
    prepared_by INTEGER NOT NULL REFERENCES users(id),
    preparation_time TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    dilution_factor REAL,
    volume_prepared REAL,
    volume_unit_id INTEGER REFERENCES units(id),
    notes TEXT
);

-- ================================
-- MEASUREMENT DATA SYSTEM
-- ================================

-- High-frequency time-series data (separate for performance)
CREATE TABLE time_series_measurements (
    id INTEGER PRIMARY KEY,
    instrument_id INTEGER NOT NULL REFERENCES instruments(id),
    experiment_run_id INTEGER REFERENCES experiment_runs(id),
    measurement_type_id INTEGER NOT NULL REFERENCES measurement_types(id),
    timestamp TIMESTAMP NOT NULL,
    value REAL NOT NULL,
    unit_id INTEGER REFERENCES units(id),
    quality_flag TEXT DEFAULT 'good', -- 'good', 'suspect', 'bad'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Discrete measurements from samples and manual readings
CREATE TABLE discrete_measurements (
    id INTEGER PRIMARY KEY,
    measurement_id TEXT, -- Optional human-readable ID
    sample_id INTEGER REFERENCES samples(id),
    instrument_id INTEGER REFERENCES instruments(id),
    experiment_run_id INTEGER REFERENCES experiment_runs(id),
    measurement_type_id INTEGER NOT NULL REFERENCES measurement_types(id),
    measured_by INTEGER REFERENCES users(id),
    measurement_time TIMESTAMP NOT NULL,
    value REAL,
    text_value TEXT,
    binary_data BLOB, -- For chromatograms, spectra
    unit_id INTEGER REFERENCES units(id),
    method_reference TEXT,
    quality_flag TEXT DEFAULT 'good',
    notes TEXT,
    metadata TEXT, -- JSON for instrument-specific data
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    
    -- Ensure at least one value type is present
    CHECK (value IS NOT NULL OR text_value IS NOT NULL OR binary_data IS NOT NULL)
);

-- ================================
-- PROCESS CONTROL & PARAMETERS
-- ================================

CREATE TABLE process_parameters (
    id INTEGER PRIMARY KEY,
    experiment_run_id INTEGER NOT NULL REFERENCES experiment_runs(id),
    parameter_name TEXT NOT NULL,
    setpoint_value REAL,
    unit_id INTEGER REFERENCES units(id),
    control_method TEXT, -- 'manual', 'pid', 'cascade'
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(experiment_run_id, parameter_name)
);

CREATE TABLE process_events (
    id INTEGER PRIMARY KEY,
    experiment_run_id INTEGER NOT NULL REFERENCES experiment_runs(id),
    event_time TIMESTAMP NOT NULL,
    event_type TEXT NOT NULL, -- 'feed_addition', 'sample_collection', 'parameter_change'
    description TEXT NOT NULL,
    performed_by INTEGER REFERENCES users(id),
    event_data TEXT, -- JSON object with event-specific data
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ================================
-- AUDIT AND COMPLIANCE
-- ================================

CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY,
    table_name TEXT NOT NULL,
    record_id INTEGER NOT NULL,
    operation TEXT NOT NULL, -- 'INSERT', 'UPDATE', 'DELETE'
    old_values TEXT, -- JSON
    new_values TEXT, -- JSON
    changed_by INTEGER REFERENCES users(id),
    change_reason TEXT,
    timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ================================
-- INDEXES FOR PERFORMANCE
-- ================================

-- Time-series query optimization
CREATE INDEX idx_timeseries_instrument_time ON time_series_measurements(instrument_id, timestamp);
CREATE INDEX idx_timeseries_run_type_time ON time_series_measurements(experiment_run_id, measurement_type_id, timestamp);
CREATE INDEX idx_timeseries_timestamp ON time_series_measurements(timestamp);

-- Discrete measurements
CREATE INDEX idx_discrete_sample_type ON discrete_measurements(sample_id, measurement_type_id);
CREATE INDEX idx_discrete_instrument_time ON discrete_measurements(instrument_id, measurement_time);
CREATE INDEX idx_discrete_run_time ON discrete_measurements(experiment_run_id, measurement_time);

-- Experiments and runs
CREATE INDEX idx_experiments_project_status ON experiments(project_id, status);
CREATE INDEX idx_runs_experiment_time ON experiment_runs(experiment_id, start_time);

-- Samples
CREATE INDEX idx_samples_run_time ON samples(experiment_run_id, collection_time);
CREATE INDEX idx_samples_type_time ON samples(sample_type, collection_time);

-- Audit trail
CREATE INDEX idx_audit_table_record ON audit_log(table_name, record_id);
CREATE INDEX idx_audit_timestamp ON audit_log(timestamp);

-- ================================
-- VIEWS FOR COMMON QUERIES
-- ================================

-- Current instrument status
CREATE VIEW v_instrument_status AS
SELECT 
    i.id,
    i.name,
    i.serial_number,
    it.manufacturer,
    it.model,
    i.status,
    i.last_calibration_date,
    i.calibration_due_date,
    CASE 
        WHEN i.calibration_due_date < date('now') THEN 'overdue'
        WHEN i.calibration_due_date < date('now', '+7 days') THEN 'due_soon'
        ELSE 'current'
    END as calibration_status
FROM instruments i
JOIN instrument_types it ON i.instrument_type_id = it.id;

-- Active experiments summary
CREATE VIEW v_active_experiments AS
SELECT 
    e.id,
    e.experiment_id,
    e.name,
    p.name as project_name,
    u.first_name || ' ' || u.last_name as created_by_name,
    e.status,
    e.actual_start_date,
    COUNT(er.id) as run_count
FROM experiments e
JOIN projects p ON e.project_id = p.id
JOIN users u ON e.created_by = u.id
LEFT JOIN experiment_runs er ON e.id = er.experiment_id
WHERE e.status IN ('planned', 'running')
GROUP BY e.id, e.experiment_id, e.name, p.name, u.first_name, u.last_name, e.status, e.actual_start_date;

-- Latest measurements per type per run
CREATE VIEW v_latest_measurements AS
WITH latest_discrete AS (
    SELECT 
        experiment_run_id,
        measurement_type_id,
        MAX(measurement_time) as latest_time
    FROM discrete_measurements
    GROUP BY experiment_run_id, measurement_type_id
),
latest_timeseries AS (
    SELECT 
        experiment_run_id,
        measurement_type_id,
        MAX(timestamp) as latest_time
    FROM time_series_measurements
    WHERE experiment_run_id IS NOT NULL
    GROUP BY experiment_run_id, measurement_type_id
)
SELECT 
    dm.experiment_run_id,
    mt.code as measurement_type,
    mt.name as measurement_name,
    dm.value,
    dm.measurement_time,
    'discrete' as measurement_source
FROM discrete_measurements dm
JOIN latest_discrete ld ON dm.experiment_run_id = ld.experiment_run_id 
    AND dm.measurement_type_id = ld.measurement_type_id 
    AND dm.measurement_time = ld.latest_time
JOIN measurement_types mt ON dm.measurement_type_id = mt.id

UNION ALL

SELECT 
    tsm.experiment_run_id,
    mt.code as measurement_type,
    mt.name as measurement_name,
    tsm.value,
    tsm.timestamp as measurement_time,
    'timeseries' as measurement_source
FROM time_series_measurements tsm
JOIN latest_timeseries lts ON tsm.experiment_run_id = lts.experiment_run_id 
    AND tsm.measurement_type_id = lts.measurement_type_id 
    AND tsm.timestamp = lts.latest_time
JOIN measurement_types mt ON tsm.measurement_type_id = mt.id;
```

### Data Population Scripts

```sql
-- ================================
-- REFERENCE DATA POPULATION
-- ================================

-- Common units
INSERT INTO units (symbol, name, unit_type, conversion_factor, base_unit_id) VALUES
('°C', 'Degrees Celsius', 'temperature', 1.0, NULL),
('°F', 'Degrees Fahrenheit', 'temperature', 0.5556, 1),
('K', 'Kelvin', 'temperature', 1.0, NULL),
('mL', 'Milliliter', 'volume', 0.001, NULL),
('L', 'Liter', 'volume', 1.0, 4),
('μL', 'Microliter', 'volume', 0.000001, 4),
('g', 'Gram', 'mass', 1.0, NULL),
('kg', 'Kilogram', 'mass', 1000.0, 7),
('mg', 'Milligram', 'mass', 0.001, 7),
('μg', 'Microgram', 'mass', 0.000001, 7),
('g/L', 'Grams per Liter', 'concentration', 1.0, NULL),
('mg/L', 'Milligrams per Liter', 'concentration', 0.001, 11),
('μg/mL', 'Micrograms per Milliliter', 'concentration', 1.0, 12),
('%', 'Percent', 'percentage', 1.0, NULL),
('rpm', 'Revolutions per Minute', 'frequency', 1.0, NULL),
('pH', 'pH Units', 'dimensionless', 1.0, NULL),
('%DO', 'Percent Dissolved Oxygen', 'percentage', 1.0, NULL);

-- Common measurement types
INSERT INTO measurement_types (code, name, description, default_unit_id, data_type, valid_range_min, valid_range_max) VALUES
('pH', 'pH', 'Hydrogen ion concentration', 16, 'numeric', 0.0, 14.0),
('temp', 'Temperature', 'Temperature measurement', 1, 'numeric', -50.0, 150.0),
('DO', 'Dissolved Oxygen', 'Dissolved oxygen concentration', 17, 'numeric', 0.0, 100.0),
('agitation', 'Agitation Rate', 'Stirrer speed', 15, 'numeric', 0.0, 2000.0),
('glucose', 'Glucose Concentration', 'Glucose in medium', 11, 'numeric', 0.0, 100.0),
('lactate', 'Lactate Concentration', 'Lactate in medium', 11, 'numeric', 0.0, 50.0),
('biomass', 'Biomass Concentration', 'Cell dry weight', 11, 'numeric', 0.0, 200.0),
('viability', 'Cell Viability', 'Percentage of viable cells', 14, 'numeric', 0.0, 100.0),
('od600', 'Optical Density 600nm', 'Turbidity measurement', NULL, 'numeric', 0.0, 10.0),
('product_titer', 'Product Titer', 'Target product concentration', 11, 'numeric', 0.0, 1000.0);

-- Instrument types
INSERT INTO instrument_types (manufacturer, model, category, capabilities) VALUES
('Sartorius', 'BIOSTAT B-DCU', 'bioreactor', '["pH", "temp", "DO", "agitation"]'),
('Agilent', '1290 Infinity II', 'hplc', '["glucose", "lactate", "product_titer"]'),
('Thermo Fisher', 'Orion Star A211', 'ph_meter', '["pH"]'),
('Beckman Coulter', 'Vi-CELL XR', 'cell_counter', '["viability", "biomass"]'),
('Molecular Devices', 'SpectraMax M3', 'plate_reader', '["od600"]'),
('Waters', 'Xevo TQ-S', 'mass_spec', '["product_titer"]');

-- Sample users
INSERT INTO users (username, email, first_name, last_name, role) VALUES
('admin', 'admin@biotech.com', 'System', 'Administrator', 'admin'),
('jsmith', 'j.smith@biotech.com', 'Jane', 'Smith', 'scientist'),
('bchen', 'b.chen@biotech.com', 'Bob', 'Chen', 'scientist'),
('mwilson', 'm.wilson@biotech.com', 'Mary', 'Wilson', 'operator'),
('dlee', 'd.lee@biotech.com', 'David', 'Lee', 'operator');

-- Facilities
INSERT INTO facilities (name, location, facility_type) VALUES
('Research Lab A', 'Building 1, Floor 2', 'lab'),
('Pilot Plant', 'Building 2, Floor 1', 'pilot_plant'),
('QC Laboratory', 'Building 1, Floor 3', 'lab');
```

## Implementation Guidelines

### Development Standards

#### Database Connection & Configuration
```python
# database.py
import sqlite3
from contextlib import contextmanager
from typing import Generator

DATABASE_PATH = "bioprocess.db"

@contextmanager
def get_db_connection() -> Generator[sqlite3.Connection, None, None]:
    """Context manager for database connections with proper cleanup."""
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row  # Enable dict-like access
    conn.execute("PRAGMA foreign_keys = ON")  # Enforce FK constraints
    try:
        yield conn
    finally:
        conn.close()

def init_database():
    """Initialize database with schema and reference data."""
    with get_db_connection() as conn:
        # Execute schema creation scripts
        conn.executescript(open('schema.sql').read())
        conn.executescript(open('reference_data.sql').read())
        conn.commit()
```

#### Data Access Layer Patterns
```python
# models/base.py
from abc import ABC, abstractmethod
from typing import Dict, List, Optional, Any
import sqlite3

class BaseRepository(ABC):
    """Base repository pattern for data access."""
    
    def __init__(self, connection: sqlite3.Connection):
        self.conn = connection
    
    @abstractmethod
    def get_by_id(self, id: int) -> Optional[Dict[str, Any]]:
        pass
    
    @abstractmethod
    def create(self, data: Dict[str, Any]) -> int:
        pass
    
    def execute_query(self, query: str, params: tuple = ()) -> List[Dict[str, Any]]:
        """Execute SELECT query and return results as list of dicts."""
        cursor = self.conn.execute(query, params)
        return [dict(row) for row in cursor.fetchall()]
    
    def execute_write(self, query: str, params: tuple = ()) -> int:
        """Execute INSERT/UPDATE/DELETE and return affected rows or lastrowid."""
        cursor = self.conn.execute(query, params)
        return cursor.lastrowid if cursor.lastrowid else cursor.rowcount

# models/experiments.py
class ExperimentRepository(BaseRepository):
    """Repository for experiment operations."""
    
    def get_by_id(self, id: int) -> Optional[Dict[str, Any]]:
        query = """
        SELECT e.*, p.name as project_name, u.username as created_by_username
        FROM experiments e
        JOIN projects p ON e.project_id = p.id
        JOIN users u ON e.created_by = u.id
        WHERE e.id = ?
        """
        results = self.execute_query(query, (id,))
        return results[0] if results else None
    
    def create(self, data: Dict[str, Any]) -> int:
        query = """
        INSERT INTO experiments (experiment_id, name, description, project_id, 
                               objective, hypothesis, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """
        return self.execute_write(query, (
            data['experiment_id'], data['name'], data.get('description'),
            data['project_id'], data.get('objective'), 
            data.get('hypothesis'), data['created_by']
        ))
    
    def get_active_experiments(self) -> List[Dict[str, Any]]:
        """Get all active experiments with run counts."""
        return self.execute_query("SELECT * FROM v_active_experiments")
```

### Performance Optimization Strategies

#### Time-Series Data Partitioning
```sql
-- For production systems, implement time-based partitioning
-- SQLite doesn't support native partitioning, but we can simulate with separate tables

-- Monthly partitions for high-volume time-series data
CREATE TABLE time_series_measurements_2024_01 (
    LIKE time_series_measurements INCLUDING ALL
);

CREATE TABLE time_series_measurements_2024_02 (
    LIKE time_series_measurements INCLUDING ALL
);

-- Use views to union partitioned tables
CREATE VIEW v_time_series_measurements AS
SELECT * FROM time_series_measurements_2024_01
UNION ALL
SELECT * FROM time_series_measurements_2024_02
-- ... additional partitions
;
```

#### Caching Strategy
```python
# cache.py
from functools import wraps
from typing import Dict, Any, Callable
import json
import hashlib

class QueryCache:
    """Simple in-memory cache for database queries."""
    
    def __init__(self, max_size: int = 1000):
        self.cache: Dict[str, Any] = {}
        self.max_size = max_size
    
    def get_cache_key(self, query: str, params: tuple) -> str:
        """Generate cache key from query and parameters."""
        content = f"{query}:{json.dumps(params, sort_keys=True)}"
        return hashlib.md5(content.encode()).hexdigest()
    
    def get(self, query: str, params: tuple) -> Any:
        """Get cached result."""
        key = self.get_cache_key(query, params)
        return self.cache.get(key)
    
    def set(self, query: str, params: tuple, result: Any) -> None:
        """Cache query result."""
        if len(self.cache) >= self.max_size:
            # Simple LRU: remove oldest entry
            oldest_key = next(iter(self.cache))
            del self.cache[oldest_key]
        
        key = self.get_cache_key(query, params)
        self.cache[key] = result

# Decorator for caching repository methods
def cached_query(cache: QueryCache):
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(self, *args, **kwargs):
            # Only cache read operations
            if not func.__name__.startswith(('get_', 'find_', 'list_')):
                return func(self, *args, **kwargs)
            
            cache_key = f"{func.__name__}:{args}:{sorted(kwargs.items())}"
            result = cache.get(cache_key, ())
            if result is not None:
                return result
            
            result = func(self, *args, **kwargs)
            cache.set(cache_key, (), result)
            return result
        return wrapper
    return decorator
```

#### Bulk Data Operations
```python
# bulk_operations.py
from typing import List, Dict, Any, Iterator
import sqlite3

class BulkDataHandler:
    """Efficient bulk operations for high-volume data insertion."""
    
    def __init__(self, connection: sqlite3.Connection):
        self.conn = connection
    
    def bulk_insert_time_series(self, measurements: List[Dict[str, Any]], 
                               batch_size: int = 1000) -> None:
        """Efficiently insert large volumes of time-series data."""
        query = """
        INSERT INTO time_series_measurements 
        (instrument_id, experiment_run_id, measurement_type_id, timestamp, value, unit_id)
        VALUES (?, ?, ?, ?, ?, ?)
        """
        
        # Process in batches to avoid memory issues
        for batch in self._chunk_data(measurements, batch_size):
            batch_data = [
                (m['instrument_id'], m.get('experiment_run_id'), 
                 m['measurement_type_id'], m['timestamp'], 
                 m['value'], m.get('unit_id'))
                for m in batch
            ]
            self.conn.executemany(query, batch_data)
        
        self.conn.commit()
    
    def _chunk_data(self, data: List[Any], size: int) -> Iterator[List[Any]]:
        """Split data into chunks of specified size."""
        for i in range(0, len(data), size):
            yield data[i:i + size]
    
    def bulk_insert_measurements_from_csv(self, csv_file: str, 
                                        instrument_id: int) -> None:
        """Import measurements from CSV file."""
        import csv
        from datetime import datetime
        
        with open(csv_file, 'r') as file:
            reader = csv.DictReader(file)
            measurements = []
            
            for row in reader:
                measurements.append({
                    'instrument_id': instrument_id,
                    'measurement_type_id': int(row['measurement_type_id']),
                    'timestamp': datetime.fromisoformat(row['timestamp']),
                    'value': float(row['value']),
                    'unit_id': int(row['unit_id']) if row['unit_id'] else None
                })
        
        self.bulk_insert_time_series(measurements)
```

### Data Validation & Business Rules

#### Domain Validation
```python
# validation.py
from typing import Dict, Any, List, Optional
from datetime import datetime, timedelta
import re

class ValidationError(Exception):
    """Custom exception for validation errors."""
    pass

class DataValidator:
    """Business rules and data validation for bioprocess data."""
    
    @staticmethod
    def validate_experiment(data: Dict[str, Any]) -> List[str]:
        """Validate experiment data according to business rules."""
        errors = []
        
        # Experiment ID format: EXP-YYYY-NNN
        if not re.match(r'^EXP-\d{4}-\d{3}, data.get('experiment_id', '')):
            errors.append("Experiment ID must follow format EXP-YYYY-NNN")
        
        # Required fields
        required_fields = ['name', 'project_id', 'created_by']
        for field in required_fields:
            if not data.get(field):
                errors.append(f"Field '{field}' is required")
        
        # Date validations
        start_date = data.get('planned_start_date')
        end_date = data.get('planned_end_date')
        if start_date and end_date:
            if end_date <= start_date:
                errors.append("End date must be after start date")
        
        return errors
    
    @staticmethod
    def validate_measurement(data: Dict[str, Any], 
                           measurement_type: Dict[str, Any]) -> List[str]:
        """Validate measurement data against type constraints."""
        errors = []
        
        value = data.get('value')
        if value is not None:
            # Range validation
            min_val = measurement_type.get('valid_range_min')
            max_val = measurement_type.get('valid_range_max')
            
            if min_val is not None and value < min_val:
                errors.append(f"Value {value} below minimum {min_val}")
            if max_val is not None and value > max_val:
                errors.append(f"Value {value} above maximum {max_val}")
        
        # Quality flag validation
        valid_flags = ['good', 'suspect', 'bad']
        quality_flag = data.get('quality_flag', 'good')
        if quality_flag not in valid_flags:
            errors.append(f"Invalid quality flag: {quality_flag}")
        
        return errors
    
    @staticmethod
    def validate_instrument_calibration(instrument: Dict[str, Any]) -> List[str]:
        """Check if instrument calibration is current."""
        errors = []
        
        due_date = instrument.get('calibration_due_date')
        if due_date:
            due_date = datetime.fromisoformat(due_date) if isinstance(due_date, str) else due_date
            if due_date < datetime.now():
                errors.append(f"Instrument {instrument['name']} calibration overdue")
            elif due_date < datetime.now() + timedelta(days=7):
                errors.append(f"Instrument {instrument['name']} calibration due soon")
        
        return errors

# Service layer with validation
class ExperimentService:
    """Business logic layer for experiments."""
    
    def __init__(self, repository: ExperimentRepository):
        self.repository = repository
        self.validator = DataValidator()
    
    def create_experiment(self, data: Dict[str, Any]) -> int:
        """Create experiment with validation."""
        errors = self.validator.validate_experiment(data)
        if errors:
            raise ValidationError(f"Validation failed: {'; '.join(errors)}")
        
        # Generate experiment ID if not provided
        if not data.get('experiment_id'):
            data['experiment_id'] = self._generate_experiment_id()
        
        return self.repository.create(data)
    
    def _generate_experiment_id(self) -> str:
        """Generate next experiment ID in sequence."""
        from datetime import datetime
        year = datetime.now().year
        
        # Find highest experiment number for current year
        query = f"SELECT experiment_id FROM experiments WHERE experiment_id LIKE 'EXP-{year}-%' ORDER BY experiment_id DESC LIMIT 1"
        results = self.repository.execute_query(query)
        
        if results:
            last_id = results[0]['experiment_id']
            number = int(last_id.split('-')[2]) + 1
        else:
            number = 1
        
        return f"EXP-{year}-{number:03d}"
```

### Security & Compliance

#### Audit Logging
```python
# audit.py
from typing import Dict, Any, Optional
import json
from datetime import datetime

class AuditLogger:
    """Comprehensive audit logging for regulatory compliance."""
    
    def __init__(self, connection):
        self.conn = connection
    
    def log_change(self, table_name: str, record_id: int, 
                   operation: str, old_values: Optional[Dict] = None,
                   new_values: Optional[Dict] = None, 
                   user_id: Optional[int] = None,
                   reason: Optional[str] = None) -> None:
        """Log data changes for audit trail."""
        
        query = """
        INSERT INTO audit_log (table_name, record_id, operation, 
                              old_values, new_values, changed_by, change_reason)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """
        
        self.conn.execute(query, (
            table_name, record_id, operation,
            json.dumps(old_values) if old_values else None,
            json.dumps(new_values) if new_values else None,
            user_id, reason
        ))
    
    def get_audit_trail(self, table_name: str, record_id: int) -> List[Dict[str, Any]]:
        """Retrieve complete audit trail for a record."""
        query = """
        SELECT al.*, u.username as changed_by_username
        FROM audit_log al
        LEFT JOIN users u ON al.changed_by = u.id
        WHERE al.table_name = ? AND al.record_id = ?
        ORDER BY al.timestamp DESC
        """
        
        cursor = self.conn.execute(query, (table_name, record_id))
        return [dict(row) for row in cursor.fetchall()]

# Database triggers for automatic audit logging
audit_triggers = """
-- Audit trigger for experiments table
CREATE TRIGGER audit_experiments_update
AFTER UPDATE ON experiments
FOR EACH ROW
BEGIN
    INSERT INTO audit_log (table_name, record_id, operation, old_values, new_values)
    VALUES (
        'experiments', 
        NEW.id, 
        'UPDATE',
        json_object(
            'name', OLD.name,
            'description', OLD.description,
            'status', OLD.status,
            'updated_at', OLD.updated_at
        ),
        json_object(
            'name', NEW.name,
            'description', NEW.description,
            'status', NEW.status,
            'updated_at', NEW.updated_at
        )
    );
END;

-- Similar triggers for other critical tables...
CREATE TRIGGER audit_measurements_insert
AFTER INSERT ON discrete_measurements
FOR EACH ROW
BEGIN
    INSERT INTO audit_log (table_name, record_id, operation, new_values)
    VALUES (
        'discrete_measurements',
        NEW.id,
        'INSERT',
        json_object(
            'sample_id', NEW.sample_id,
            'measurement_type_id', NEW.measurement_type_id,
            'value', NEW.value,
            'measurement_time', NEW.measurement_time,
            'measured_by', NEW.measured_by
        )
    );
END;
"""
```

#### Data Integrity Constraints
```sql
-- Additional constraints for data integrity
ALTER TABLE discrete_measurements ADD CONSTRAINT chk_measurement_value_range
CHECK (
    (measurement_type_id = 1 AND value BETWEEN 0 AND 14) OR  -- pH
    (measurement_type_id = 2 AND value BETWEEN -50 AND 150) OR  -- Temperature
    (measurement_type_id = 3 AND value BETWEEN 0 AND 100) OR  -- DO
    (measurement_type_id NOT IN (1,2,3))  -- Other types - no constraint
);

-- Ensure experiment dates are logical
ALTER TABLE experiments ADD CONSTRAINT chk_experiment_dates
CHECK (
    (planned_start_date IS NULL OR planned_end_date IS NULL OR planned_end_date > planned_start_date) AND
    (actual_start_date IS NULL OR actual_end_date IS NULL OR actual_end_date > actual_start_date)
);

-- Ensure sample collection time is within experiment run window
CREATE TRIGGER trg_validate_sample_time
BEFORE INSERT ON samples
FOR EACH ROW
WHEN NEW.experiment_run_id IS NOT NULL
BEGIN
    SELECT CASE
        WHEN NEW.collection_time < (
            SELECT start_time FROM experiment_runs WHERE id = NEW.experiment_run_id
        ) THEN
            RAISE(ABORT, 'Sample collection time cannot be before run start time')
        WHEN NEW.collection_time > COALESCE((
            SELECT end_time FROM experiment_runs WHERE id = NEW.experiment_run_id
        ), datetime('now')) THEN
            RAISE(ABORT, 'Sample collection time cannot be after run end time')
    END;
END;
```

### API Design Patterns

#### RESTful API Structure
```python
# api/routes.py
from flask import Flask, request, jsonify
from flask_restful import Api, Resource
from typing import Dict, Any

app = Flask(__name__)
api = Api(app)

class ExperimentResource(Resource):
    """RESTful resource for experiments."""
    
    def __init__(self):
        self.service = ExperimentService(ExperimentRepository())
    
    def get(self, experiment_id: int = None):
        """GET /api/experiments/{id} or /api/experiments"""
        if experiment_id:
            experiment = self.service.get_by_id(experiment_id)
            if not experiment:
                return {'error': 'Experiment not found'}, 404
            return experiment
        else:
            # List experiments with pagination
            page = request.args.get('page', 1, type=int)
            limit = request.args.get('limit', 20, type=int)
            status = request.args.get('status')
            
            experiments = self.service.list_experiments(
                page=page, limit=limit, status=status
            )
            return {
                'experiments': experiments,
                'pagination': {
                    'page': page,
                    'limit': limit,
                    'total': len(experiments)
                }
            }
    
    def post(self):
        """POST /api/experiments - Create new experiment"""
        try:
            data = request.get_json()
            experiment_id = self.service.create_experiment(data)
            return {'id': experiment_id, 'message': 'Experiment created'}, 201
        except ValidationError as e:
            return {'error': str(e)}, 400
    
    def put(self, experiment_id: int):
        """PUT /api/experiments/{id} - Update experiment"""
        try:
            data = request.get_json()
            success = self.service.update_experiment(experiment_id, data)
            if success:
                return {'message': 'Experiment updated'}
            else:
                return {'error': 'Experiment not found'}, 404
        except ValidationError as e:
            return {'error': str(e)}, 400

# Register API routes
api.add_resource(ExperimentResource, 
                '/api/experiments', 
                '/api/experiments/<int:experiment_id>')

class MeasurementResource(Resource):
    """RESTful resource for measurements."""
    
    def post(self):
        """POST /api/measurements - Bulk measurement upload"""
        try:
            data = request.get_json()
            measurements = data.get('measurements', [])
            
            # Validate and insert measurements
            service = MeasurementService()
            result = service.bulk_create_measurements(measurements)
            
            return {
                'message': f'Inserted {result["inserted"]} measurements',
                'errors': result.get('errors', [])
            }, 201
        except Exception as e:
            return {'error': str(e)}, 400
    
    def get(self):
        """GET /api/measurements - Query measurements"""
        # Parse query parameters
        instrument_id = request.args.get('instrument_id', type=int)
        experiment_run_id = request.args.get('experiment_run_id', type=int)
        measurement_type = request.args.get('measurement_type')
        start_time = request.args.get('start_time')
        end_time = request.args.get('end_time')
        
        service = MeasurementService()
        measurements = service.query_measurements(
            instrument_id=instrument_id,
            experiment_run_id=experiment_run_id,
            measurement_type=measurement_type,
            start_time=start_time,
            end_time=end_time
        )
        
        return {'measurements': measurements}

api.add_resource(MeasurementResource, '/api/measurements')
```

### Integration Patterns

#### Instrument Data Import
```python
# integrations/instrument_import.py
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Iterator
import csv
import json
from datetime import datetime

class InstrumentDataParser(ABC):
    """Abstract base class for instrument-specific data parsers."""
    
    @abstractmethod
    def parse_file(self, file_path: str) -> Iterator[Dict[str, Any]]:
        """Parse instrument data file and yield measurement dictionaries."""
        pass
    
    @abstractmethod
    def get_instrument_type(self) -> str:
        """Return the instrument type this parser handles."""
        pass

class HPLCDataParser(InstrumentDataParser):
    """Parser for HPLC chromatography data."""
    
    def get_instrument_type(self) -> str:
        return "hplc"
    
    def parse_file(self, file_path: str) -> Iterator[Dict[str, Any]]:
        """Parse HPLC CSV export file."""
        with open(file_path, 'r') as file:
            reader = csv.DictReader(file)
            
            for row in reader:
                yield {
                    'measurement_type_code': row['Compound'],
                    'value': float(row['Concentration']),
                    'unit': row['Units'],
                    'retention_time': float(row['RT']),
                    'peak_area': float(row['Area']),
                    'measurement_time': datetime.fromisoformat(row['Timestamp']),
                    'quality_flag': 'good' if float(row['R²']) > 0.95 else 'suspect',
                    'metadata': {
                        'retention_time': float(row['RT']),
                        'peak_area': float(row['Area']),
                        'r_squared': float(row['R²']),
                        'method': row.get('Method', ''),
                        'injection_volume': row.get('InjVol', '')
                    }
                }

class BioreactorDataParser(InstrumentDataParser):
    """Parser for bioreactor process data."""
    
    def get_instrument_type(self) -> str:
        return "bioreactor"
    
    def parse_file(self, file_path: str) -> Iterator[Dict[str, Any]]:
        """Parse bioreactor trend data."""
        with open(file_path, 'r') as file:
            reader = csv.DictReader(file)
            
            for row in reader:
                timestamp = datetime.fromisoformat(row['Timestamp'])
                
                # Yield separate measurements for each parameter
                for param in ['pH', 'Temperature', 'DO', 'Agitation']:
                    if row.get(param):
                        yield {
                            'measurement_type_code': param.lower(),
                            'value': float(row[param]),
                            'measurement_time': timestamp,
                            'quality_flag': 'good',
                            'metadata': {
                                'setpoint': row.get(f'{param}_SP'),
                                'controller_output': row.get(f'{param}_OUT')
                            }
                        }

class DataImportService:
    """Service for importing instrument data files."""
    
    def __init__(self):
        self.parsers = {
            'hplc': HPLCDataParser(),
            'bioreactor': BioreactorDataParser()
        }
    
    def import_file(self, file_path: str, instrument_id: int, 
                   experiment_run_id: int = None) -> Dict[str, Any]:
        """Import data file for specified instrument."""
        
        # Get instrument type
        instrument = self._get_instrument(instrument_id)
        parser = self.parsers.get(instrument['category'])
        
        if not parser:
            raise ValueError(f"No parser available for instrument type: {instrument['category']}")
        
        # Parse and import data
        measurements = []
        errors = []
        
        try:
            for measurement_data in parser.parse_file(file_path):
                # Enrich with instrument and run info
                measurement_data.update({
                    'instrument_id': instrument_id,
                    'experiment_run_id': experiment_run_id
                })
                
                # Validate measurement
                validation_errors = self._validate_measurement(measurement_data)
                if validation_errors:
                    errors.extend(validation_errors)
                    continue
                
                measurements.append(measurement_data)
            
            # Bulk insert measurements
            if measurements:
                bulk_handler = BulkDataHandler(self.conn)
                bulk_handler.bulk_insert_measurements(measurements)
            
            return {
                'imported': len(measurements),
                'errors': errors,
                'file_path': file_path
            }
            
        except Exception as e:
            return {
                'imported': 0,
                'errors': [f"Import failed: {str(e)}"],
                'file_path': file_path
            }
```

### Migration & Deployment

#### Database Migration System
```python
# migrations/migration_manager.py
import sqlite3
from typing import List, Dict
import os
from datetime import datetime

class Migration:
    """Base class for database migrations."""
    
    def __init__(self, version: str, description: str):
        self.version = version
        self.description = description
        self.timestamp = datetime.now()
    
    def up(self, connection: sqlite3.Connection) -> None:
        """Apply the migration."""
        raise NotImplementedError
    
    def down(self, connection: sqlite3.Connection) -> None:
        """Rollback the migration."""
        raise NotImplementedError

class MigrationManager:
    """Manages database schema migrations."""
    
    def __init__(self, connection: sqlite3.Connection):
        self.conn = connection
        self._ensure_migration_table()
    
    def _ensure_migration_table(self) -> None:
        """Create migration tracking table if it doesn't exist."""
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                description TEXT NOT NULL,
                applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
    
    def get_applied_migrations(self) -> List[str]:
        """Get list of applied migration versions."""
        cursor = self.conn.execute("SELECT version FROM schema_migrations ORDER BY version")
        return [row[0] for row in cursor.fetchall()]
    
    def apply_migration(self, migration: Migration) -> None:
        """Apply a single migration."""
        try:
            migration.up(self.conn)
            self.conn.execute(
                "INSERT INTO schema_migrations (version, description) VALUES (?, ?)",
                (migration.version, migration.description)
            )
            self.conn.commit()
            print(f"Applied migration {migration.version}: {migration.description}")
        except Exception as e:
            self.conn.rollback()
            raise Exception(f"Failed to apply migration {migration.version}: {str(e)}")
    
    def rollback_migration(self, migration: Migration) -> None:
        """Rollback a single migration."""
        try:
            migration.down(self.conn)
            self.conn.execute("DELETE FROM schema_migrations WHERE version = ?", (migration.version,))
            self.conn.commit()
            print(f"Rolled back migration {migration.version}")
        except Exception as e:
            self.conn.rollback()
            raise Exception(f"Failed to rollback migration {migration.version}: {str(e)}")

# Example migration
class AddInstrumentMaintenanceLog(Migration):
    """Add maintenance logging for instruments."""
    
    def __init__(self):
        super().__init__("20241201_001", "Add instrument maintenance log table")
    
    def up(self, connection: sqlite3.Connection) -> None:
        connection.execute("""
            CREATE TABLE instrument_maintenance_log (
                id INTEGER PRIMARY KEY,
                instrument_id INTEGER NOT NULL REFERENCES instruments(id),
                maintenance_type TEXT NOT NULL,
                performed_by INTEGER NOT NULL REFERENCES users(id),
                start_time TIMESTAMP NOT NULL,
                end_time TIMESTAMP,
                description TEXT,
                parts_replaced TEXT,
                cost DECIMAL(10,2),
                next_maintenance_due DATE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        connection.execute("""
            CREATE INDEX idx_maintenance_instrument_date 
            ON instrument_maintenance_log(instrument_id, start_time)
        """)
    
    def down(self, connection: sqlite3.Connection) -> None:
        connection.execute("DROP TABLE IF EXISTS instrument_maintenance_log")
```

### Production Deployment

#### Environment Configuration
```python
# config.py
import os
from dataclasses import dataclass
from typing import Optional

@dataclass
class DatabaseConfig:
    """Database configuration settings."""
    path: str
    enable_wal_mode: bool = True
    cache_size: int = -64000  # 64MB cache
    temp_store: str = "memory"
    journal_mode: str = "WAL"
    synchronous: str = "NORMAL"
    foreign_keys: bool = True

@dataclass
class AppConfig:
    """Application configuration."""
    environment: str
    debug: bool
    database: DatabaseConfig
    log_level: str = "INFO"
    api_key: Optional[str] = None
    backup_interval_hours: int = 24

def get_config() -> AppConfig:
    """Load configuration based on environment."""
    env = os.getenv("ENVIRONMENT", "development")
    
    if env == "production":
        return AppConfig(
            environment="production",
            debug=False,
            database=DatabaseConfig(
                path="/data/bioprocess_production.db",
                enable_wal_mode=True,
                cache_size=-128000,  # 128MB for production
            ),
            log_level="WARNING",
            api_key=os.getenv("API_KEY"),
            backup_interval_hours=6
        )
    elif env == "testing":
        return AppConfig(
            environment="testing",
            debug=True,
            database=DatabaseConfig(
                path=":memory:",
                enable_wal_mode=False,
            ),
            log_level="DEBUG"
        )
    else:  # development
        return AppConfig(
            environment="development",
            debug=True,
            database=DatabaseConfig(
                path="bioprocess_dev.db",
            ),
            log_level="DEBUG"
        )

# Database optimization for production
def optimize_database(connection: sqlite3.Connection, config: DatabaseConfig) -> None:
    """Apply production database optimizations."""
    if config.enable_wal_mode:
        connection.execute(f"PRAGMA journal_mode = {config.journal_mode}")
    
    connection.execute(f"PRAGMA cache_size = {config.cache_size}")
    connection.execute(f"PRAGMA temp_store = {config.temp_store}")
    connection.execute(f"PRAGMA synchronous = {config.synchronous}")
    connection.execute(f"PRAGMA foreign_keys = {config.foreign_keys}")
    
    # Additional optimizations
    connection.execute("PRAGMA optimize")
    connection.execute("PRAGMA auto_vacuum = INCREMENTAL")
```

## Technical Considerations

### Regulatory Compliance (FDA 21 CFR Part 11)

1. **Electronic Records**: All measurement data must be stored with complete audit trails
2. **Electronic Signatures**: Critical operations require user authentication and reason codes
3. **Data Integrity**: Use checksums and validation rules to ensure data accuracy
4. **Access Controls**: Role-based permissions with time-limited sessions

### Scalability Considerations

1. **Time-Series Partitioning**: Implement monthly/quarterly partitions for high-volume data
2. **Read Replicas**: Consider PostgreSQL migration for production with read replicas
3. **Data Archival**: Automated archival of historical data older than retention period
4. **Caching Strategy**: Redis for frequently accessed reference data and query results

### Performance Monitoring

```python
# monitoring.py
import time
import logging
from functools import wraps
from typing import Callable

def monitor_query_performance(logger: logging.Logger):
    """Decorator to monitor and log query performance."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            start_time = time.time()
            try:
                result = func(*args, **kwargs)
                execution_time = time.time() - start_time
                
                if execution_time > 1.0:  # Log slow queries
                    logger.warning(f"Slow query detected: {func.__name__} took {execution_time:.2f}s")
                
                return result
            except Exception as e:
                execution_time = time.time() - start_time
                logger.error(f"Query failed: {func.__name__} after {execution_time:.2f}s - {str(e)}")
                raise
        return wrapper
    return decorator

# Database maintenance tasks
class DatabaseMaintenance:
    """Automated database maintenance operations."""
    
    @staticmethod
    def analyze_tables(connection: sqlite3.Connection) -> None:
        """Update table statistics for query optimization."""
        connection.execute("ANALYZE")
    
    @staticmethod
    def vacuum_database(connection: sqlite3.Connection) -> None:
        """Reclaim space and defragment database."""
        connection.execute("VACUUM")
    
    @staticmethod
    def cleanup_old_audit_logs(connection: sqlite3.Connection, days: int = 2555) -> None:
        """Archive audit logs older than specified days (7 years default for FDA compliance)."""
        query = """
        DELETE FROM audit_log 
        WHERE timestamp < date('now', '-{} days')
        AND table_name NOT IN ('experiments', 'discrete_measurements')
        """.format(days)
        connection.execute(query)
```

## Conclusion

This data model provides a robust foundation for bioprocess data management with:

- **Regulatory Compliance**: Full audit trails and data integrity controls
- **Scalability**: Optimized for high-volume time-series data
- **Flexibility**: JSON columns for instrument-specific metadata
- **Performance**: Strategic indexing and caching for analytical queries
- **Maintainability**: Clear separation of concerns and comprehensive validation

The recommended implementation starts with SQLite for development but provides a clear migration path to PostgreSQL for production environments requiring higher concurrency and advanced features.
