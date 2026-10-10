#!/usr/bin/env python3
"""Generate ER diagram for the database schema using eralchemy2."""

import os
import sys
import warnings
from pathlib import Path

# Add the backend directory to Python path so we can import app modules
backend_dir = Path(__file__).parent.parent.parent
sys.path.insert(0, str(backend_dir))

# Set environment variables for database connection (documentation build)
os.environ.setdefault("DATABASE_URL", "postgresql://localhost/fermplot_docs")


def generate_er_diagram():
    """Generate ER diagram from SQLAlchemy models using eralchemy2."""
    from app.models.base import Base
    from app.models.domain import Measurement, MeasurementType, Unit, UploadedFile

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        from eralchemy2 import render_er

    # Ensure all models are imported so they're in the metadata
    _ = (Unit, MeasurementType, UploadedFile, Measurement)

    # Ensure _static directory exists
    output_file = Path(__file__).parent / "_static" / "schema-diagram.svg"
    output_file.parent.mkdir(exist_ok=True)

    render_er(Base, str(output_file))
    size = output_file.stat().st_size
    if size > 2 * 1024 * 1024:
        raise ValueError(f"Schema diagram is {size:,} bytes; maximum is 2 MiB")

    print(f"✅ Generated ER diagram using eralchemy2: {output_file}")
    return True


if __name__ == "__main__":
    success = generate_er_diagram()
    sys.exit(0 if success else 1)
