FermPlot Database Documentation
===============================

Welcome to the FermPlot database documentation. This documentation is automatically generated from the SQLAlchemy model definitions in the codebase.

.. toctree::
   :maxdepth: 2
   :caption: Database Schema:

   database/index
   database/models

Overview
--------

FermPlot uses PostgreSQL as its primary database with SQLAlchemy ORM for data modeling and Alembic for migrations. The database schema is designed to handle bioprocess time-series data with flexible metadata support.

Key Features:

* **Flexible Measurement Storage**: Support for numeric, text, JSON, and binary measurement values
* **Time-Series Optimized**: Efficient storage and querying of time-based data
* **Metadata Rich**: JSONB columns for flexible metadata storage
* **Type Safety**: Strong typing with UUID primary keys and proper foreign key relationships

Quick Start
-----------

To explore the database schema:

1. **View Models**: Check the :doc:`database/models` section for detailed model definitions
2. **Schema Overview**: See :doc:`database/index` for table relationships
3. **Live Data**: Use the ``/api/schema`` endpoint for current database state

Database Connection
-------------------

The database uses PostgreSQL with the following connection pattern:

.. code-block:: python

   DATABASE_URL = "postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@db:5432/fermplot"

Migrations are managed through Alembic in the ``backend/alembic/versions/`` directory.

Indices and tables
==================

* :ref:`genindex`
* :ref:`modindex`
* :ref:`search`