from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import os
from pathlib import Path

# Create data directory if not exists
DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

# Read database URL from environment with sensible default
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/fermplot.db")

# Only pass sqlite-specific connect args when using sqlite
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Create tables
from app.models.bioprocess import Base
Base.metadata.create_all(bind=engine)
