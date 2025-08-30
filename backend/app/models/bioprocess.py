from sqlalchemy import Column, String, Float, Integer, DateTime, JSON, Text, ForeignKey, Index
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship
from datetime import datetime

Base = declarative_base()

class UploadedFile(Base):
    __tablename__ = "uploaded_files"
    
    id = Column(String, primary_key=True)  # UUID
    filename = Column(String, nullable=False)
    upload_date = Column(DateTime, default=datetime.utcnow)
    file_size = Column(Integer)
    status = Column(String, default="processing")  # processing, completed, failed
    error_message = Column(Text, nullable=True)
    file_metadata = Column(JSON, nullable=True)  # Store column info, time ranges, etc.
    
    # Relationship to measurements
    measurements = relationship("BioprocessMeasurement", back_populates="file")

class BioprocessMeasurement(Base):
    """Store individual measurements with their time and type"""
    __tablename__ = "bioprocess_measurements"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    file_id = Column(String, ForeignKey("uploaded_files.id"), nullable=False)
    time_hours = Column(Float, nullable=False)
    variable_name = Column(String, nullable=False)  # Original column name
    variable_display_name = Column(String, nullable=False)  # For UI display
    value = Column(Float, nullable=True)
    unit = Column(String, nullable=True)
    
    # Relationship
    file = relationship("UploadedFile", back_populates="measurements")
    
    # Create index for faster queries
    __table_args__ = (
        Index('idx_file_time_var', 'file_id', 'time_hours', 'variable_name'),
    )

class ProcessedData(Base):
    """Store processed/interpolated data for faster retrieval"""
    __tablename__ = "processed_data"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    file_id = Column(String, ForeignKey("uploaded_files.id"), nullable=False)
    time_hours = Column(Float, nullable=False)
    data_json = Column(JSON, nullable=False)  # All variables at this time point
    
    __table_args__ = (
        Index('idx_file_time', 'file_id', 'time_hours'),
    )