"""Report a prepared starter template as a preview, or instantiate it as one board.

Preview writes nothing. Instantiate publishes every artifact, definition,
materialization, board, item, citation, receipt and audit row in one transaction, or
publishes none of them.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.domain import Artifact
from app.schemas.artifact_templates import (
    TemplateBindings,
    TemplatePreviewItem,
    TemplatePreviewRead,
)
from app.schemas.artifacts import PAYLOAD_SCHEMA_BUILD, RENDERER_PROFILE
from app.schemas.boards import (
    BoardCitationWrite,
    BoardCreate,
    BoardItemLayout,
    BoardItemWrite,
)
from app.services import artifacts as artifact_service
from app.services import boards as board_service
from app.services.artifact_kinds import prepare_artifact
from app.services.artifact_templates import PreparedTemplate, narrative_spec
from app.services.command_receipts import CommandContext, CommandResult
from app.services.starter_templates import NARRATIVE_KIND


def preview_template(prepared: PreparedTemplate) -> TemplatePreviewRead:
    """Report the whole prepared template; no artifact, board or domain row exists."""
    template = prepared.template
    items = []
    for item in prepared.items:
        if item.kind == NARRATIVE_KIND:
            items.append(
                TemplatePreviewItem(
                    item_key=item.item_key,
                    kind=item.kind,
                    title=f"{prepared.values['title']}: {item.caption}",
                    payload=None,
                    payload_bytes=prepared.narrative_bytes,
                    warnings=[],
                    cites=list(item.cites),
                )
            )
            continue
        result = prepared.prepared[item.item_key]
        items.append(
            TemplatePreviewItem(
                item_key=item.item_key,
                kind=item.kind,
                title=prepared.specs[item.item_key].title,
                payload=result.payload,
                payload_bytes=result.payload_bytes,
                definition_hash=result.definition_hash,
                input_vector_hash=result.input_vector_hash,
                warnings=result.warnings,
                cites=list(item.cites),
            )
        )
    return TemplatePreviewRead(
        key=template.key,
        version=template.version,
        hash=template.hash,
        mode=template.mode,
        items=items,
        total_payload_bytes=prepared.payload_bytes,
        total_retained_points=prepared.retained_points,
        total_discovered_series=prepared.discovered_series,
        renderer_profile=RENDERER_PROFILE,
        renderer_build=PAYLOAD_SCHEMA_BUILD,
        captured_at=prepared.captured_at,
    )


def instantiate_template(
    db: Session, context: CommandContext, prepared: PreparedTemplate, bindings: TemplateBindings
) -> CommandResult:
    """Publish every artifact, its evidence, the board and its citations, or none of them.

    The whole prepared set is fenced under one pass of share locks, so the board's items
    are mutually coherent or the command publishes nothing. The narrative is prepared
    last, inside this transaction, because its citations name materializations that only
    exist once the evidence items are inserted.
    """
    template = prepared.template
    artifact_service.fence_prepared(
        db, context.workspace_id, list(prepared.prepared.values())
    )
    published: dict[str, Artifact] = {
        item_key: artifact_service.insert_artifact(
            db, context, prepared.specs[item_key], prepared.prepared[item_key]
        )
        for item_key in prepared.evidence_keys
    }
    db.flush()
    for item in prepared.items:
        if item.kind != NARRATIVE_KIND:
            continue
        spec = narrative_spec(item, prepared.values, published)
        published[item.item_key] = artifact_service.insert_artifact(
            db, context, spec, prepare_artifact(db, context.actor, spec)
        )
    db.flush()
    document = BoardCreate(
        title=prepared.values["title"],
        mode=template.mode,
        items=[
            BoardItemWrite(
                item_key=item.item_key,
                artifact_id=published[item.item_key].id,
                caption=item.caption,
                layout=BoardItemLayout(column_span=item.column_span),
                citations=[
                    BoardCitationWrite(
                        evidence_item_key=key,
                        materialization_id=published[key].head_materialization_id,
                    )
                    for key in item.cites
                ],
            )
            for item in prepared.items
        ],
    )
    board = board_service.create_board(
        db,
        context,
        document,
        board_service.resolve_document(
            db,
            context.workspace_id,
            document,
            slots={item.item_key: item.source.item_key for item in prepared.items},
        ),
        template=board_service.TemplateOrigin(
            key=template.key,
            version=template.version,
            hash=template.hash,
            bindings=bindings.model_dump(mode="json", exclude_none=True),
        ),
    )
    return CommandResult(
        status_code=201,
        result_kind="board",
        result_id=board.id,
        record_revision=board.record_revision,
        context_revision=None,
    )
