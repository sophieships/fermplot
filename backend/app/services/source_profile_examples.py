"""Preview the staged examples attached to source profile revisions."""

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.core.layout_profile import LayoutProfile, LayoutRefusal
from app.models.domain import StagedSourceFile
from app.schemas.auth import Principal
from app.schemas.source_files import SourceFilePreview, SourceFileRefusalRead
from app.services.channel_rules import Rules
from app.services.source_file_preview import admit_preview
from app.services.source_preview_jobs import preview_request, verified_result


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
    actor: Principal,
    layout: LayoutProfile,
    timezone: str | None,
    rules: Rules,
) -> Example:
    """Read the worker preview of a staged example under its layout and channel rules.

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
    result = verified_result(db, actor, row, preview_request(layout, timezone, rules))
    assert result.result is not None
    preview = SourceFilePreview.model_validate_json(result.result)
    signature = json.loads(result.layout_signature) if result.layout_signature is not None else None
    return Example(row.sha256, timezone, preview.preview_digest, preview.refusal, signature)
