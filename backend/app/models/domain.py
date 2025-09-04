from sqlalchemy import Column, String, Text, ForeignKey, Float, DateTime, Numeric, LargeBinary
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import relationship
from sqlalchemy.sql import text
from datetime import datetime

from app.models.bioprocess import Base


class Unit(Base):
    __tablename__ = "units"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text('uuid_generate_v4()'))
    symbol = Column(String(20), nullable=False, unique=True)
    name = Column(String(100), nullable=False)
    unit_type = Column(String(50), nullable=False)
    conversion_factor = Column(Numeric(15, 6), nullable=True)
    base_unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text('CURRENT_TIMESTAMP'))
    updated_at = Column(DateTime(timezone=True), server_default=text('CURRENT_TIMESTAMP'))


class MeasurementType(Base):
    __tablename__ = "measurement_types"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text('uuid_generate_v4()'))
    code = Column(String(50), nullable=False, unique=True)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    default_unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    data_type = Column(String(20), nullable=False)
    valid_range_min = Column(Float, nullable=True)
    valid_range_max = Column(Float, nullable=True)
    metadata_schema = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text('CURRENT_TIMESTAMP'))
    updated_at = Column(DateTime(timezone=True), server_default=text('CURRENT_TIMESTAMP'))


class Measurement(Base):
    __tablename__ = "measurements"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text('uuid_generate_v4()'))
    experiment_run_id = Column(UUID(as_uuid=True), ForeignKey("experiment_runs.id"), nullable=True)
    instrument_id = Column(UUID(as_uuid=True), ForeignKey("instruments.id"), nullable=True)
    sample_id = Column(UUID(as_uuid=True), ForeignKey("samples.id"), nullable=True)
    measurement_type_id = Column(UUID(as_uuid=True), ForeignKey("measurement_types.id"), nullable=False)
    time = Column(DateTime(timezone=True), nullable=False)
    unit_id = Column(UUID(as_uuid=True), ForeignKey("units.id"), nullable=True)
    quality = Column(String(20), nullable=False, default="good")
    metadata_json = Column('metadata', JSONB, nullable=True)
    value_numeric = Column(Float, nullable=True)
    value_text = Column(Text, nullable=True)
    value_json = Column(JSONB, nullable=True)
    binary_data = Column(LargeBinary, nullable=True)
