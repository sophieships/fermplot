"""Core domain models for FermPlot bioprocess data management.

This module contains the main SQLAlchemy models that define the FermPlot database schema.
The schema is designed to handle bioprocess time-series data with flexible metadata support.

Key Features:
    * Time-series measurement storage with multiple value types
    * Flexible metadata using JSONB columns
    * Standardized units and measurement types
    * File lifecycle tracking
    * UUID-based primary keys for global uniqueness

Example:
    Creating a measurement with metadata:
    
    >>> measurement = Measurement(
    ...     time_hours=24.5,
    ...     value_numeric=85.3,
    ...     measurement_metadata={
    ...         'variable_name': 'do_percent',
    ...         'variable_display_name': 'DO (%)',
    ...         'unit_symbol': '%'
    ...     }
    ... )
"""

from sqlalchemy import Column, String, Text, ForeignKey, Float, Numeric, LargeBinary, Integer
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.sql import text
from datetime import datetime

from app.models.base import Base


class Unit(Base):
    """Measurement units with conversion factors and hierarchical relationships.
    
    Manages units of measurement for bioprocess data, including conversion factors
    for unit standardization and hierarchical relationships between related units.
    
    The units table supports:
    
    * **Unit standardization**: Common symbols (°C, %, g/L, hours)
    * **Unit conversion**: Conversion factors between related units
    * **Hierarchical units**: Base unit relationships (e.g., mL → L)
    * **Type categorization**: Group units by measurement type
    
    Attributes:
        id: Primary key UUID, auto-generated
        symbol: Short unit symbol (e.g., '°C', '%', 'g/L'). Must be unique.
        name: Full unit name (e.g., 'degrees Celsius', 'percent', 'grams per liter')
        unit_type: Category of unit (e.g., 'temperature', 'concentration', 'time')
        conversion_factor: Multiplier to convert to base unit (optional)
        base_unit_id: Reference to base unit for conversion (optional, self-referential)
        created_at: Timestamp of unit creation
        updated_at: Timestamp of last unit modification
    
    Example:
        Creating a temperature unit:
        
        >>> celsius = Unit(
        ...     symbol='°C',
        ...     name='degrees Celsius',
        ...     unit_type='temperature'
        ... )
        
        Creating a derived unit with conversion:
        
        >>> fahrenheit = Unit(
        ...     symbol='°F',
        ...     name='degrees Fahrenheit', 
        ...     unit_type='temperature',
        ...     conversion_factor=1.8,
        ...     base_unit_id=celsius.id
        ... )
    """
    __tablename__ = "units"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text('uuid_generate_v4()'))
    """Primary key UUID, auto-generated on insert."""
    
    symbol = Column(String(20), nullable=False, unique=True)
    """Short unit symbol (e.g., '°C', '%', 'g/L'). Must be unique across all units."""
    
    name = Column(String(100), nullable=False)
    """Full descriptive name of the unit (e.g., 'degrees Celsius', 'percent')."""
    
    unit_type = Column(String(50), nullable=False)
    """Category or type of unit (e.g., 'temperature', 'concentration', 'time')."""
    
    conversion_factor = Column(Numeric(15, 6), nullable=True)
    """Multiplier to convert this unit to its base unit. None if this is a base unit."""
    
    base_unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    """Reference to base unit for conversion. Self-referential foreign key."""
    
    created_at = Column("created_at", nullable=False, server_default=text('CURRENT_TIMESTAMP'))
    """Timestamp when this unit was created."""
    
    updated_at = Column("updated_at", nullable=False, server_default=text('CURRENT_TIMESTAMP'))
    """Timestamp when this unit was last modified."""


class MeasurementType(Base):
    """Standardized measurement types for bioprocess data validation and organization.
    
    Defines the types of measurements that can be recorded, including their expected
    data types, units, validation ranges, and metadata schemas. This ensures consistent
    data collection and enables proper validation of measurement values.
    
    Common bioprocess measurement types:
    
    * **Process parameters**: dissolved_oxygen, ph, temperature, agitation_rate
    * **Biomass indicators**: optical_density, dry_cell_weight, viable_cell_count  
    * **Substrate/Product**: glucose_concentration, product_titer, byproduct_levels
    * **Gas analysis**: oxygen_uptake_rate, carbon_dioxide_evolution_rate
    
    Attributes:
        id: Primary key UUID, auto-generated
        code: Unique internal code (e.g., 'do_percent', 'ph', 'temperature_c')
        name: Human-readable name (e.g., 'Dissolved Oxygen', 'pH', 'Temperature')
        description: Detailed description of measurement and methodology
        default_unit_id: Reference to default unit for this measurement type
        data_type: Expected data type ('numeric', 'text', 'json', 'binary')
        valid_range_min: Minimum valid value for numeric measurements
        valid_range_max: Maximum valid value for numeric measurements  
        metadata_schema: JSON schema for validating measurement metadata
        created_at: Timestamp of measurement type creation
        updated_at: Timestamp of last modification
    
    Example:
        Creating a dissolved oxygen measurement type:
        
        >>> do_type = MeasurementType(
        ...     code='do_percent',
        ...     name='Dissolved Oxygen',
        ...     description='Percentage of dissolved oxygen saturation',
        ...     data_type='numeric',
        ...     valid_range_min=0.0,
        ...     valid_range_max=200.0,
        ...     metadata_schema={
        ...         'properties': {
        ...             'sensor_type': {'type': 'string'},
        ...             'calibration_date': {'type': 'string', 'format': 'date'}
        ...         }
        ...     }
        ... )
    """
    __tablename__ = "measurement_types"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text('uuid_generate_v4()'))
    """Primary key UUID, auto-generated on insert."""
    
    code = Column(String(50), nullable=False, unique=True)
    """Unique internal code for this measurement type (e.g., 'do_percent', 'ph')."""
    
    name = Column(String(100), nullable=False)
    """Human-readable name for this measurement type (e.g., 'Dissolved Oxygen')."""
    
    description = Column(Text, nullable=True)
    """Detailed description of the measurement type and methodology."""
    
    default_unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    """Reference to the default unit for this measurement type."""
    
    data_type = Column(String(20), nullable=False, server_default='numeric')
    """Expected data type: 'numeric', 'text', 'json', or 'binary'."""
    
    valid_range_min = Column(Numeric(15, 6), nullable=True)
    """Minimum valid value for numeric measurements. None if no minimum."""
    
    valid_range_max = Column(Numeric(15, 6), nullable=True)
    """Maximum valid value for numeric measurements. None if no maximum."""
    
    metadata_schema = Column(JSONB, nullable=True)
    """JSON schema for validating measurement metadata structure."""
    
    created_at = Column("created_at", nullable=False, server_default=text('CURRENT_TIMESTAMP'))
    """Timestamp when this measurement type was created."""
    
    updated_at = Column("updated_at", nullable=False, server_default=text('CURRENT_TIMESTAMP'))
    """Timestamp when this measurement type was last modified."""


class UploadedFile(Base):
    """File upload tracking and metadata storage for bioprocess CSV files.
    
    Manages the lifecycle of uploaded CSV files containing bioprocess data, from
    initial upload through processing completion. Stores file metadata and processing
    status to enable file management and data traceability.
    
    File Processing Workflow:
    
    1. **Upload**: File uploaded with status='processing'
    2. **Parse**: CSV parsed and validated 
    3. **Store**: Measurements extracted and stored in database
    4. **Complete**: Status updated to 'completed' or 'failed'
    
    The upload_metadata field stores flexible information about:
    
    * **Processing info**: Row counts, column mappings, parsing errors
    * **File characteristics**: Time ranges, variable names, data quality metrics
    * **User context**: Experiment metadata, batch information, processing notes
    
    Attributes:
        id: Primary key UUID, auto-generated
        filename: Original filename of uploaded CSV
        file_size: Size of uploaded file in bytes
        status: Processing status ('processing', 'completed', 'failed')
        upload_metadata: JSONB containing processing and context metadata
        created_at: Timestamp of initial file upload
    
    Example:
        Creating an uploaded file record:
        
        >>> uploaded_file = UploadedFile(
        ...     filename='experiment_batch_01.csv',
        ...     file_size=1048576,
        ...     status='completed',
        ...     upload_metadata={
        ...         'total_rows': 2500,
        ...         'columns_detected': ['Time (h)', 'DO (%)', 'pH', 'OD 600'],
        ...         'time_ranges': {
        ...             'do_percent': [0.0, 96.5],
        ...             'ph': [0.0, 96.5]
        ...         },
        ...         'experiment_id': 'EXP-2024-001',
        ...         'processing_info': 'Successfully processed all measurements'
        ...     }
        ... )
    """
    __tablename__ = "uploaded_files"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text('uuid_generate_v4()'))
    """Primary key UUID, auto-generated on insert."""
    
    filename = Column(String(255), nullable=False)
    """Original filename of the uploaded CSV file."""
    
    file_size = Column(Integer, nullable=False)
    """Size of the uploaded file in bytes."""
    
    status = Column(String(20), nullable=False, server_default='completed')
    """Processing status: 'processing', 'completed', or 'failed'."""
    
    upload_metadata = Column(JSONB, nullable=True)
    """Flexible metadata about file processing, experiment context, and data characteristics."""
    
    created_at = Column("created_at", nullable=False, server_default=text('CURRENT_TIMESTAMP'))
    """Timestamp when the file was initially uploaded."""


class Measurement(Base):
    """Core time-series measurement data with flexible value types and rich metadata.
    
    The central table for storing all bioprocess measurement data. Designed to handle
    diverse measurement types (numeric, text, JSON, binary) with precise time tracking
    and extensive metadata support for data provenance and analysis.
    
    Key Design Features:
    
    * **Flexible Value Storage**: Four value columns support different data types
    * **Precise Time Tracking**: Float time_hours allows sub-minute precision  
    * **Rich Metadata**: JSONB metadata stores variable names, units, processing info
    * **Quality Tracking**: Quality flags for data validation and filtering
    * **Efficient Indexing**: Strategic indexes for time-series queries
    
    Value Column Usage:
    
    * **value_numeric**: Standard numeric measurements (temperature, pH, concentrations)
    * **value_text**: Text-based measurements (observations, status indicators)
    * **value_json**: Structured data (complex analysis results, nested measurements)
    * **binary_data**: Binary data (images, spectral data, raw sensor output)
    
    Time Storage:
    
    The time_hours field stores time as hours since experiment start, allowing:
    
    * Sub-minute precision for high-frequency measurements
    * Easy time-based calculations and filtering
    * Consistent time representation across different sampling frequencies
    
    Attributes:
        id: Primary key UUID, auto-generated
        file_id: Reference to source uploaded file (optional for manual entries)
        measurement_type_id: Reference to measurement type definition
        time_hours: Time point in hours since experiment start
        unit_id: Reference to measurement unit (optional if specified in metadata)
        quality: Data quality indicator ('good', 'questionable', 'bad', 'interpolated')
        measurement_metadata: JSONB containing variable names, units, processing info
        value_numeric: Numeric measurement value (most common)
        value_text: Text-based measurement value
        value_json: JSON/structured measurement value
        binary_data: Binary measurement data
    
    Example:
        Creating a dissolved oxygen measurement:
        
        >>> measurement = Measurement(
        ...     time_hours=24.5,
        ...     value_numeric=85.3,
        ...     quality='good',
        ...     measurement_metadata={
        ...         'variable_name': 'do_percent',
        ...         'variable_display_name': 'DO (%)',
        ...         'unit_symbol': '%',
        ...         'sensor_id': 'DO_SENSOR_001',
        ...         'calibration_factor': 1.02
        ...     }
        ... )
        
        Creating a text observation:
        
        >>> observation = Measurement(
        ...     time_hours=48.0,
        ...     value_text='Culture appears healthy with normal color',
        ...     quality='good',
        ...     measurement_metadata={
        ...         'variable_name': 'visual_observation',
        ...         'observer': 'lab_technician_001',
        ...         'observation_type': 'visual_inspection'
        ...     }
        ... )
    """
    __tablename__ = "measurements"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text('uuid_generate_v4()'))
    """Primary key UUID, auto-generated on insert."""
    
    file_id = Column(UUID(as_uuid=True), ForeignKey("uploaded_files.id"), nullable=True)
    """Reference to source uploaded file. Null for manually entered measurements."""
    
    measurement_type_id = Column(UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=False)
    """Reference to measurement type definition for validation and categorization."""
    
    time_hours = Column(Float, nullable=False)
    """Time point in hours since experiment start. Float allows sub-minute precision."""
    
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    """Reference to measurement unit. Optional if unit specified in metadata."""
    
    quality = Column(String(20), nullable=False, server_default="good")
    """Data quality indicator: 'good', 'questionable', 'bad', 'interpolated'."""
    
    measurement_metadata = Column('metadata', JSONB, nullable=True)
    """Flexible metadata including variable names, units, sensor info, processing details."""
    
    value_numeric = Column(Float, nullable=True)
    """Numeric measurement value. Used for most bioprocess measurements."""
    
    value_text = Column(Text, nullable=True)
    """Text-based measurement value. Used for observations, status indicators."""
    
    value_json = Column(JSONB, nullable=True)
    """JSON/structured measurement value. Used for complex analysis results."""
    
    binary_data = Column(LargeBinary, nullable=True)
    """Binary measurement data. Used for images, spectral data, raw sensor output."""