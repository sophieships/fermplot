from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
import os
from pathlib import Path

# Create data directory if not exists
DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

# Read database URL from environment with sensible default
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/fermplot.db")

# Configure engine
# Keep SQLite-specific connect args for local dev; add pool_pre_ping for robustness
is_sqlite = DATABASE_URL.startswith("sqlite")
connect_args = {"check_same_thread": False} if is_sqlite else {}
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args=connect_args,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

from app.models.bioprocess import Base  # Ensure models are imported for Alembic's metadata
