"""Create the run and source for an uploaded file."""

import uuid
from datetime import datetime, timezone as tz
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.run_status import RunStatus
from app.core.source_interpretation import SourceInterpretation
from app.models.domain import DataSource, Run, UploadedFile


def create_run_and_datasource(
    db: Session,
    *,
    safe_name: str,
    interpretation: SourceInterpretation,
    uploaded_file: UploadedFile,
    checksum: str,
    workspace_id: uuid.UUID,
    source_kind: str,
) -> tuple[Run, DataSource]:
    """Create a new run and attached data source for an uploaded file."""
    run_name = Path(safe_name).stem
    db_run = Run(
        workspace_id=workspace_id,
        name=run_name,
        status=RunStatus.DRAFT,
        timezone=interpretation.timezone,
        run_metadata={"source_file": safe_name},
    )
    db.add(db_run)
    db.flush()

    db_data_source = DataSource(
        id=uploaded_file.id,
        workspace_id=workspace_id,
        run_id=db_run.id,
        uploaded_file_id=uploaded_file.id,
        source_type="csv_upload",
        source_kind=source_kind,
        interpretation_timezone=interpretation.timezone,
        timestamp_policy=interpretation.timestamp_policy,
        parser_version=interpretation.parser_version,
        interpretation_options=interpretation.options,
        source_name=safe_name,
        checksum=checksum,
        ingested_at=datetime.now(tz.utc),
    )
    db.add(db_data_source)
    db.flush()

    return db_run, db_data_source
