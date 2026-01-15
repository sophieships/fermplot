"""SQLAlchemy declarative base for FermPlot database models.

Provides the common base class that all ORM models inherit from.
Centralizes metadata handling and column/relationship patterns.

Usage:
    >>> from app.models.base import Base
    >>> class MyModel(Base):
    ...     __tablename__ = 'my_table'
    ...     # ... column definitions
"""

from sqlalchemy.orm import declarative_base

Base = declarative_base()
