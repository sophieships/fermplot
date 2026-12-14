"""Board reads and the commands that place, reorder, rebind and archive board items.

A board holds arrangement, never evidence. Placing an item names an artifact; removing
one deletes a row on the board and nothing else, so the artifact, its versions and its
dependency edges survive. A narrative's citations are pinned to exact materializations,
so refreshing the artifact an item shows changes what the item displays and leaves every
citation where its author put it until an explicit rebind moves it.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from app.auth import active_workspace, workspace_not_found
from app.core.board_limits import BoardItemOrigin
from app.core.clock import utc_now
from app.core.digests import ARTIFACT_V1, canonical_bytes
from app.core.listing import keyset_page, search_keyset
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import (
    Artifact,
    ArtifactMaterialization,
    AuditAction,
    Board,
    BoardCitation,
    BoardItem,
    TargetType,
)
from app.schemas.artifacts import MarkdownPayload
from app.schemas.auth import Principal
from app.schemas.boards import (
    BoardCitationRead,
    BoardDetail,
    BoardDocument,
    BoardItemRead,
    BoardItemWrite,
    BoardPage,
    BoardRead,
    BoardTemplateProvenance,
)
from app.schemas.publication_layout import PublicationLayout
from app.services.artifacts import freshness_of_many
from app.services.attribution import artifact_attribution
from app.services.audit import log_event
from app.services.command_receipts import CommandContext, CommandResult
from app.services.initiating_authority import initiating_authority_fields

_NARRATIVE_KIND = "markdown:v1"
_MARKDOWN = TypeAdapter(MarkdownPayload)


class BoardRefused(Refusal):
    """One board edit named an item, binding or citation the board cannot hold."""

    def __init__(self, code: str) -> None:
        super().__init__(RefusalKind.INVALID, code, headers=NO_STORE)


@dataclass(frozen=True)
class TemplateOrigin:
    """The starter template an instantiation persists on the board and every item."""

    key: str
    version: int
    hash: str
    bindings: dict[str, object]


@dataclass(frozen=True)
class ResolvedItem:
    """One submitted item after its artifact, evidence and citations were resolved."""

    write: BoardItemWrite
    position: int
    artifact: Artifact
    materialization: ArtifactMaterialization
    citations: tuple[tuple[str, ArtifactMaterialization], ...]
    template_slot: str | None


def visible_board(
    db: Session, workspace_id: UUID, board_id: UUID, *, for_update: bool = False
) -> Board:
    """Return one board this workspace owns, or a generic not-found.

    Two commands under different idempotency keys take different advisory locks, so a
    command must hold the board row itself before it compares ``If-Match`` against the
    stored revision. Without ``for_update`` both read the same revision, both pass the
    precondition, and the loser is refused by the board's guard trigger rather than by
    the precondition it actually failed.

    Raises:
        HTTPException: The board is hidden, foreign or absent (404).
    """
    statement = select(Board).where(Board.id == board_id, Board.workspace_id == workspace_id)
    if for_update:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    board = db.scalar(statement)
    if board is None:
        raise workspace_not_found()
    return board


def _authorship(row: Board | BoardItem) -> Literal["human", "agent"]:
    return "human" if row.principal_type == "user" else "agent"


def _provenance(row: Board | BoardItem, *, slot: bool) -> BoardTemplateProvenance | None:
    if row.template_key is None:
        return None
    return BoardTemplateProvenance(
        key=row.template_key,
        version=cast(int, row.template_version),
        hash=cast(str, row.template_hash),
        slot=cast(BoardItem, row).template_slot if slot else None,
    )


def _board_read(board: Board) -> BoardRead:
    return BoardRead(
        id=board.id,
        title=board.title,
        state=board.state,
        record_revision=board.record_revision,
        item_count=board.item_count,
        template=_provenance(board, slot=False),
        template_bindings=board.template_bindings,
        creator=artifact_attribution(board),
        authorship=_authorship(board),
        created_at=board.created_at,
        archived_at=board.archived_at,
    )


def _read_items(db: Session, board_id: UUID) -> list[BoardItem]:
    return list(
        db.scalars(
            select(BoardItem).where(BoardItem.board_id == board_id).order_by(BoardItem.position)
        ).all()
    )


def _head_materialization_id(artifact: Artifact) -> UUID:
    materialization_id = artifact.head_materialization_id
    if materialization_id is None:
        raise BoardRefused("board_item_evidence_missing")
    return materialization_id


def _shown_ids(items: list[BoardItem], artifacts: dict[UUID, Artifact]) -> dict[UUID, UUID]:
    """Name the materialization each item shows: its own pin, or its artifact's head."""
    return {
        item.id: item.pinned_materialization_id
        or _head_materialization_id(artifacts[item.artifact_id])
        for item in items
    }


def _citation_reads(
    citations: list[BoardCitation], shown_by_key: dict[str, UUID]
) -> list[BoardCitationRead]:
    return [
        BoardCitationRead(
            evidence_item_key=citation.evidence_item_key,
            artifact_id=citation.cited_artifact_id,
            version_id=citation.cited_version_id,
            materialization_id=citation.cited_materialization_id,
            payload_hash=citation.cited_payload_hash,
            state=(
                "current"
                if shown_by_key[citation.evidence_item_key] == citation.cited_materialization_id
                else "older"
            ),
        )
        for citation in citations
    ]


def read_board(db: Session, actor: Principal, board_id: UUID) -> BoardDetail:
    """Read one board, the evidence each item shows and the state of every citation."""
    workspace_id = active_workspace(actor).id
    board = visible_board(db, workspace_id, board_id)
    items = _read_items(db, board.id)
    if not items:
        return BoardDetail(board=_board_read(board), items=[])
    artifacts = {
        row.id: row
        for row in db.scalars(
            select(Artifact).where(Artifact.id.in_({item.artifact_id for item in items}))
        ).all()
    }
    shown = _shown_ids(items, artifacts)
    rows = {
        row.id: row
        for row in db.scalars(
            select(ArtifactMaterialization).where(
                ArtifactMaterialization.id.in_(set(shown.values()))
            )
        ).all()
    }
    freshness = freshness_of_many(
        db,
        workspace_id,
        [(artifacts[item.artifact_id], rows[shown[item.id]]) for item in items],
    )
    citations: dict[UUID, list[BoardCitation]] = defaultdict(list)
    for citation in db.scalars(
        select(BoardCitation)
        .where(BoardCitation.board_id == board.id)
        .order_by(BoardCitation.item_id, BoardCitation.ordinal)
    ).all():
        citations[citation.item_id].append(citation)
    shown_by_key = {item.item_key: shown[item.id] for item in items}
    return BoardDetail(
        board=_board_read(board),
        items=[
            BoardItemRead(
                id=item.id,
                item_key=item.item_key,
                position=item.position,
                artifact_id=item.artifact_id,
                kind=item.kind,
                title=artifacts[item.artifact_id].title,
                binding=item.binding,
                materialization_id=shown[item.id],
                pinned_version_id=item.pinned_version_id,
                caption=item.caption,
                layout=PublicationLayout.model_validate(item.layout),
                origin=item.origin,
                template=_provenance(item, slot=True),
                author=artifact_attribution(item),
                authorship=_authorship(item),
                freshness=freshness[shown[item.id]],
                citations=_citation_reads(citations[item.id], shown_by_key),
                created_at=item.created_at,
            )
            for item in items
        ],
    )


def read_boards(
    db: Session,
    actor: Principal,
    *,
    limit: int,
    cursor: str | None,
    state: str | None,
    search: str | None,
) -> BoardPage:
    """List this workspace's boards newest first, behind a stable scoped cursor."""
    workspace_id = active_workspace(actor).id
    scope = f"boards:{workspace_id}:{state or 'all'}"
    statement = select(Board).where(Board.workspace_id == workspace_id)
    if state is not None:
        statement = statement.where(Board.state == state)
    statement, scope = search_keyset(statement, scope, Board.title, search)
    page, next_cursor = keyset_page(
        db,
        statement,
        scope=scope,
        cursor=cursor,
        limit=limit,
        moment=Board.created_at,
        identity=Board.id,
    )
    return BoardPage(items=[_board_read(row) for row in page], next_cursor=next_cursor)


def _document_evidence(
    db: Session, workspace_id: UUID, document: BoardDocument, artifacts: dict[UUID, Artifact]
) -> dict[UUID, ArtifactMaterialization]:
    narratives: set[UUID] = set()
    evidence: set[UUID] = set()
    for item in document.items:
        artifact = artifacts.get(item.artifact_id)
        if artifact is None:
            continue
        identity = item.pinned_materialization_id or artifact.head_materialization_id
        if identity is not None:
            target = narratives if artifact.kind == _NARRATIVE_KIND else evidence
            target.add(identity)
        evidence.update(citation.materialization_id for citation in item.citations)

    rows = {}
    for ids, read_payload in ((narratives, True), (evidence - narratives, False)):
        if ids:
            query = select(ArtifactMaterialization).where(
                ArtifactMaterialization.workspace_id == workspace_id,
                ArtifactMaterialization.id.in_(ids),
            )
            if not read_payload:
                query = query.options(defer(ArtifactMaterialization.payload, raiseload=True))
            rows.update((row.id, row) for row in db.scalars(query))
    return rows


def _visible_materialization(
    evidence: Mapping[UUID, ArtifactMaterialization], identity: UUID
) -> ArtifactMaterialization:
    row = evidence.get(identity)
    if row is None:
        raise workspace_not_found()
    return row


def _narrative_pins(
    materialization: ArtifactMaterialization,
) -> tuple[tuple[str | None, UUID], ...]:
    """Return the label and the evidence each of one narrative's saved citations froze.

    Raises:
        BoardRefused: The saved narrative payload is not readable under this build, so
            no citation set can be compared against it.
    """
    try:
        payload = _MARKDOWN.validate_json(canonical_bytes(materialization.payload, ARTIFACT_V1))
    except (ValidationError, ValueError) as exc:
        raise BoardRefused("board_narrative_unsupported") from exc
    return tuple((citation.label, citation.materialization_id) for citation in payload.citations)


def _resolve_citations(
    evidence: Mapping[UUID, ArtifactMaterialization],
    item: BoardItemWrite,
    narrative: ArtifactMaterialization,
    kinds: Mapping[str, str],
    artifact_by_key: dict[str, UUID],
    ambiguous: frozenset[str],
) -> tuple[tuple[str, ArtifactMaterialization], ...]:
    """Bind each citation to a same-board evidence item and its exact pinned evidence.

    Every narrative item is resolved, including one submitted with no citations, so a
    placed narrative always carries exactly the pins its own saved payload froze. The
    materialization alone identifies the cited item only while one item shows that
    artifact; where two do, the narrative's own label is what says which of them the
    author meant, and a citation that disagrees with it is refused.

    Raises:
        BoardRefused: The cited key is absent, names a narrative rather than evidence,
            names evidence of another item's artifact, contradicts the label its
            narrative froze for two items showing one artifact, or the set of pins
            disagrees with the ones frozen into the narrative's own saved payload.
    """
    pins = _narrative_pins(narrative)
    resolved = []
    for citation in item.citations:
        key = citation.evidence_item_key
        if key not in kinds:
            raise BoardRefused("board_citation_evidence_unknown")
        if kinds[key] == _NARRATIVE_KIND:
            raise BoardRefused("board_citation_not_evidence")
        row = _visible_materialization(evidence, citation.materialization_id)
        if row.artifact_id != artifact_by_key[key]:
            raise BoardRefused("board_citation_evidence_mismatch")
        if key in ambiguous and (key, row.id) not in pins:
            raise BoardRefused("board_citation_label_mismatch")
        resolved.append((key, row))
    if {row.id for _, row in resolved} != {pin for _, pin in pins}:
        raise BoardRefused("board_citation_mismatch")
    return tuple(resolved)


def resolve_document(
    db: Session,
    workspace_id: UUID,
    document: BoardDocument,
    *,
    slots: dict[str, str] | None = None,
) -> list[ResolvedItem]:
    """Resolve every submitted item's artifact, evidence and citations before any write.

    Raises:
        HTTPException: A named artifact, materialization or citation is hidden, foreign,
            absent or does not belong where the item claims it does.
    """
    if not document.items:
        return []
    by_id = {
        row.id: row
        for row in db.scalars(
            select(Artifact)
            .where(
                Artifact.id.in_({item.artifact_id for item in document.items}),
                Artifact.workspace_id == workspace_id,
            )
            .order_by(Artifact.id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
    }
    evidence = _document_evidence(db, workspace_id, document, by_id)
    artifacts = {}
    shown = {}
    for item in document.items:
        artifact = by_id.get(item.artifact_id)
        if artifact is None:
            raise workspace_not_found()
        row = _visible_materialization(
            evidence, item.pinned_materialization_id or _head_materialization_id(artifact)
        )
        if row.artifact_id != artifact.id:
            raise workspace_not_found()
        artifacts[item.item_key] = artifact
        shown[item.item_key] = row
    kinds = {key: artifact.kind for key, artifact in artifacts.items()}
    identities = {key: artifact.id for key, artifact in artifacts.items()}
    placements = Counter(identities.values())
    ambiguous = frozenset(
        key for key, artifact_id in identities.items() if placements[artifact_id] > 1
    )
    resolved = []
    for position, item in enumerate(document.items, start=1):
        narrative = kinds[item.item_key] == _NARRATIVE_KIND
        if item.citations and not narrative:
            raise BoardRefused("board_citations_not_narrative")
        resolved.append(
            ResolvedItem(
                write=item,
                position=position,
                artifact=artifacts[item.item_key],
                materialization=shown[item.item_key],
                citations=(
                    _resolve_citations(
                        evidence,
                        item,
                        shown[item.item_key],
                        kinds,
                        identities,
                        ambiguous,
                    )
                    if narrative
                    else ()
                ),
                template_slot=None if slots is None else slots.get(item.item_key),
            )
        )
    return resolved


def _refuse_archived_placements(
    resolved: list[ResolvedItem], kept: dict[str, UUID] | None = None
) -> None:
    """Refuse an item that newly places an archived artifact, naming that item.

    An item that keeps its key and its artifact stays placed after the artifact is
    archived, because a narrative may still cite it; publication names it instead.

    Raises:
        HTTPException: 409 ``artifact_archived`` with the item key.
    """
    kept = kept or {}
    for item in resolved:
        key = item.write.item_key
        if item.artifact.state == "archived" and kept.get(key) != item.artifact.id:
            raise HTTPException(
                409, detail={"code": "artifact_archived", "item_key": key}, headers=NO_STORE
            )


def _new_item(
    context: CommandContext, board_id: UUID, item: ResolvedItem, template: TemplateOrigin | None
) -> BoardItem:
    write = item.write
    return BoardItem(
        id=uuid4(),
        board_id=board_id,
        workspace_id=context.workspace_id,
        item_key=write.item_key,
        position=item.position,
        artifact_id=item.artifact.id,
        kind=item.artifact.kind,
        binding=write.binding,
        pinned_version_id=(item.materialization.version_id if write.binding == "pinned" else None),
        pinned_materialization_id=(item.materialization.id if write.binding == "pinned" else None),
        caption=write.caption,
        layout=write.layout.model_dump(mode="json"),
        origin="manual" if template is None else "template",
        template_key=None if template is None else template.key,
        template_version=None if template is None else template.version,
        template_hash=None if template is None else template.hash,
        template_slot=item.template_slot,
        **initiating_authority_fields(context.actor),
    )


def _citation_rows(
    context: CommandContext, board_id: UUID, item: BoardItem, resolved: ResolvedItem
) -> list[BoardCitation]:
    return [
        BoardCitation(
            id=uuid4(),
            board_id=board_id,
            workspace_id=context.workspace_id,
            item_id=item.id,
            narrative_kind=_NARRATIVE_KIND,
            ordinal=ordinal,
            evidence_item_key=key,
            cited_artifact_id=row.artifact_id,
            cited_version_id=row.version_id,
            cited_materialization_id=row.id,
            cited_payload_hash=row.payload_hash,
        )
        for ordinal, (key, row) in enumerate(resolved.citations)
    ]


def _write_citations(
    db: Session,
    context: CommandContext,
    board_id: UUID,
    rows: list[BoardItem],
    resolved: list[ResolvedItem],
) -> None:
    """Pin every citation once the whole item list is placed.

    ``board_citations_evidence_fkey`` is checked as each row is written, so a narrative
    may only be pinned to an item the board already holds. Writing the items first is
    what lets a narrative cite evidence placed after it.
    """
    for row, item in zip(rows, resolved, strict=True):
        db.add_all(_citation_rows(context, board_id, row, item))
    db.flush()


def _board_audit(
    db: Session,
    context: CommandContext,
    action: AuditAction,
    board: Board,
    after: Mapping[str, object],
) -> None:
    log_event(
        db,
        ctx=context.audit,
        action=action,
        target_type=TargetType.BOARD,
        target_id=str(board.id),
        after=after,
        workspace_id=context.workspace_id,
        strict=True,
    )


def create_board(
    db: Session,
    context: CommandContext,
    document: BoardDocument,
    resolved: list[ResolvedItem],
    *,
    template: TemplateOrigin | None = None,
) -> Board:
    """Insert one board with its complete ordered item list and citation pins."""
    board = Board(
        id=uuid4(),
        workspace_id=context.workspace_id,
        title=document.title,
        state="active",
        record_revision=1,
        item_count=len(resolved),
        template_key=None if template is None else template.key,
        template_version=None if template is None else template.version,
        template_hash=None if template is None else template.hash,
        template_bindings=None if template is None else template.bindings,
        **initiating_authority_fields(context.actor),
    )
    db.add(board)
    db.flush()
    rows = [_new_item(context, board.id, item, template) for item in resolved]
    db.add_all(rows)
    db.flush()
    _write_citations(db, context, board.id, rows, resolved)
    _board_audit(
        db,
        context,
        AuditAction.CREATE,
        board,
        {
            "item_count": board.item_count,
            "template_key": board.template_key,
            "item_keys": [item.write.item_key for item in resolved],
        },
    )
    return board


def create_board_command(
    db: Session, context: CommandContext, document: BoardDocument
) -> CommandResult:
    """Create a draft board from a submitted document."""
    resolved = resolve_document(db, context.workspace_id, document)
    _refuse_archived_placements(resolved)
    board = create_board(db, context, document, resolved)
    return CommandResult(
        status_code=201,
        result_kind="board",
        result_id=board.id,
        record_revision=board.record_revision,
        context_revision=None,
    )


def _detached_origin(stored: BoardItem, item: ResolvedItem) -> BoardItemOrigin:
    """Return the origin a retained item keeps, or the detach it explicitly asked for.

    Raises:
        BoardRefused: A manual item cannot be detached from a template it never had.
    """
    if not item.write.detached:
        return stored.origin
    if stored.origin == "manual":
        raise BoardRefused("board_item_not_from_template")
    return "detached"


def update_board(
    db: Session, context: CommandContext, board: Board, document: BoardDocument
) -> CommandResult:
    """Replace a board's title, arrangement and complete ordered item list.

    Items keep their identity, placement time and template provenance while their key
    and artifact are unchanged; an item removed here loses its place on the board and
    nothing else. Every citation pin is rewritten from the submitted document, so a
    narrative only follows new evidence when its author explicitly rebinds it.
    """
    resolved = resolve_document(db, context.workspace_id, document)
    stored = {item.item_key: item for item in _read_items(db, board.id)}
    _refuse_archived_placements(resolved, {key: row.artifact_id for key, row in stored.items()})
    submitted = {item.write.item_key: item for item in resolved}
    retained = {
        key: row
        for key, row in stored.items()
        if key in submitted and row.artifact_id == submitted[key].artifact.id
    }
    for citation in db.scalars(
        select(BoardCitation).where(BoardCitation.board_id == board.id)
    ).all():
        db.delete(citation)
    db.flush()
    for key, row in stored.items():
        if key not in retained:
            db.delete(row)
    db.flush()
    rows = []
    for item in resolved:
        row = retained.get(item.write.item_key)
        if row is None:
            row = _new_item(context, board.id, item, None)
            db.add(row)
        else:
            row.position = item.position
            row.binding = item.write.binding
            row.pinned_version_id = (
                item.materialization.version_id if item.write.binding == "pinned" else None
            )
            row.pinned_materialization_id = (
                item.materialization.id if item.write.binding == "pinned" else None
            )
            row.caption = item.write.caption
            row.layout = item.write.layout.model_dump(mode="json")
            row.origin = _detached_origin(row, item)
        rows.append(row)
    db.flush()
    _write_citations(db, context, board.id, rows, resolved)
    board.title = document.title
    board.item_count = len(resolved)
    board.record_revision += 1
    db.flush()
    _board_audit(
        db,
        context,
        AuditAction.UPDATE,
        board,
        {
            "item_count": board.item_count,
            "item_keys": [item.write.item_key for item in resolved],
            "detached_keys": sorted(
                item.write.item_key for item in resolved if item.write.detached
            ),
        },
    )
    return CommandResult(
        status_code=200,
        result_kind="board",
        result_id=board.id,
        record_revision=board.record_revision,
        context_revision=None,
    )


def archive_board(db: Session, context: CommandContext, board: Board) -> CommandResult:
    """Archive the identity; every item, artifact and citation pin is preserved exactly."""
    if board.state == "archived":
        raise HTTPException(409, detail={"code": "board_already_archived"}, headers=NO_STORE)
    board.state = "archived"
    board.archived_at = utc_now()
    board.record_revision += 1
    db.flush()
    _board_audit(db, context, AuditAction.UPDATE, board, {"state": "archived"})
    return CommandResult(
        status_code=200,
        result_kind="board",
        result_id=board.id,
        record_revision=board.record_revision,
        context_revision=None,
    )
