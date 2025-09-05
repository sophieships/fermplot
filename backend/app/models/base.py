"""
Database base model configuration for FermPlot.

This module provides the SQLAlchemy declarative base class used by all
database models in the FermPlot application.
"""

from sqlalchemy.ext.declarative import declarative_base

# SQLAlchemy declarative base class
# All database models inherit from this base class
Base = declarative_base()
"""
SQLAlchemy declarative base class for all FermPlot database models.

This base class provides:

* Automatic table name generation from class names
* Common metadata handling
* Consistent column and relationship patterns

Usage:
    >>> from app.models.base import Base
    >>> class MyModel(Base):
    ...     __tablename__ = 'my_table'
    ...     # ... column definitions
"""