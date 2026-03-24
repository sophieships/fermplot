Database Models
===============

This section provides detailed documentation for all SQLAlchemy models in the FermPlot database schema.

.. currentmodule:: app.models

Base Model
----------

.. automodule:: app.models.base
   :members:
   :undoc-members:
   :show-inheritance:

Core Domain Models  
------------------

.. automodule:: app.models.domain
   :members:
   :undoc-members:
   :show-inheritance:
   :noindex:

Model Relationships
-------------------

The following diagram shows the relationships between models:

.. code-block:: text

    Unit
    ├── symbol (unique)
    ├── conversion_factor
    ├── conversion_offset
    └── base_unit_id → Unit.id (self-referential)

    MeasurementType  
    ├── code (unique)
    ├── data_type
    ├── default_unit_id → Unit.id
    └── metadata_schema (JSONB)

    UploadedFile
    ├── filename
    ├── file_size  
    ├── status
    └── upload_metadata (JSONB)

    Measurement
    ├── file_id → UploadedFile.id
    ├── measurement_type_id → MeasurementType.id
    ├── unit_id → Unit.id
    ├── time_hours (Float)
    ├── value_numeric (Float)
    ├── value_text (Text)
    ├── value_json (JSONB)
    ├── binary_data (LargeBinary)  
    └── measurement_metadata (JSONB)

    MeasurementNormalized
    ├── unit_id → Unit.id
    ├── original_unit_id → Unit.id
    ├── value_numeric (Float)
    └── original_value (Float)

Usage Examples
--------------

Here are common usage patterns for the models:

Creating a Measurement
~~~~~~~~~~~~~~~~~~~~~~

.. code-block:: python

    from app.models.domain import Measurement, Unit, MeasurementType
    
    # Create a dissolved oxygen measurement
    measurement = Measurement(
        time_hours=24.5,
        value_numeric=85.3,
        measurement_metadata={
            'variable_name': 'do_percent',
            'variable_display_name': 'DO (%)',
            'unit_symbol': '%'
        }
    )

Querying Time-Series Data
~~~~~~~~~~~~~~~~~~~~~~~~~

.. code-block:: python

    # Get all measurements for a file, ordered by time
    measurements = session.query(Measurement)\
        .filter(Measurement.file_id == file_id)\
        .order_by(Measurement.time_hours)\
        .all()
    
    # Get measurements within a time range  
    measurements = session.query(Measurement)\
        .filter(
            Measurement.file_id == file_id,
            Measurement.time_hours.between(0.0, 48.0)
        )\
        .all()

Working with Metadata
~~~~~~~~~~~~~~~~~~~~~

.. code-block:: python

    # Query by metadata
    do_measurements = session.query(Measurement)\
        .filter(
            Measurement.measurement_metadata['variable_name'].astext == 'do_percent'
        )\
        .all()
    
    # Update metadata
    measurement.measurement_metadata = {
        **measurement.measurement_metadata,
        'calibrated': True,
        'calibration_date': '2024-09-04'
    }
