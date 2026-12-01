"""Preview the staged examples attached to source profile revisions."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.layout_profile.grammar import LayoutProfile
from app.core.layout_profile.refusal import LayoutRefusal
from app.kernel.refusals import NotVisible
from app.models.domain import StagedSourceFile
from app.schemas.source_files import SourceFileRefusalRead
from app.services.channel_rules import Rules
from app.services.source_file_preview import admit_preview, read_staged_file


@dataclass(frozen=True)
class Example:
    """What a layout reads from an example file: its checksum, zone, digest and refusal.

    ``layout_signature`` is the signature of the table the layout found, absent when it
    could not read the file.
    """

    sha256: str
    timezone: str | None
    preview_digest: str | None
    refusal: SourceFileRefusalRead | None
    layout_signature: dict[str, Any] | None = None


def read_example(
    db: Session,
    row: StagedSourceFile,
    storage_root: Path,
    layout: LayoutProfile,
    timezone: str | None,
    rules: Rules,
) -> Example:
    """Preview a staged example file under a layout and channel rules, writing nothing.

    A layout the preview cannot read the file under comes back with its refusal and no
    digest; one ingestion would refuse comes back with both.

    Raises:
        NotVisible: The staged file's bytes are gone.
        Refusal: ``413 preview_bound_exceeded`` for a file over a preview bound.
    """
    try:
        admit_preview(row, layout)
    except LayoutRefusal as exc:
        refusal = SourceFileRefusalRead(code=exc.code, message=str(exc), context=dict(exc.context))
        return Example(row.sha256, timezone, None, refusal)
    try:
        read = read_staged_file(db, row, storage_root / row.file_path, layout, timezone, rules)
    except FileNotFoundError as exc:
        raise NotVisible() from exc
    preview = read.preview
    return Example(
        row.sha256, timezone, preview.preview_digest, preview.refusal, read.layout_signature
    )
