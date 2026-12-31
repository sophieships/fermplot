"""Human publication of a board as an immutable edition, and the edition reads.

Nothing is prepared or refreshed on the way to an edition. The command pins exact
materializations the publisher reviewed, requires every pinned definition to be the
artifact's current one and every input vector to be fresh and mutually coherent under
share locks taken in canonical identity order, ending with the catalogue epoch, and
then inserts the edition, its ordered item pins, its citation pins and the strict audit row
in one transaction. A refusal publishes nothing.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field, replace
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, defer

from app.auth import active_workspace, assert_record_revision, workspace_not_found
from app.core.clock import transaction_now
from app.core.digests import ARTIFACT_V1, canonical_bytes, canonical_digest
from app.core.listing import keyset_page, search_keyset
from app.core.payload_limits import REPORT_CHART_PANEL_LIMIT
from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import (
    REPORT_RETAINED_POINT_LIMIT,
    Artifact,
    ArtifactDependency,
    ArtifactInputManifest,
    ArtifactMaterialization,
    ArtifactVersion,
    AuditAction,
    Board,
    BoardCitation,
    BoardItem,
    ExperimentResponseSpecVersion,
    ReportPublication,
    ReportPublicationCitation,
    ReportPublicationItem,
    ScientificManifestSource,
    TargetType,
)
from app.schemas.artifact_kpi import KpiPayload
from app.schemas.artifacts import (
    ArtifactAttribution,
    ArtifactPayload,
    MarkdownPayload,
    ResponseTablePayload,
    SeriesPayload,
)
from app.schemas.auth import Principal
from app.schemas.effects_artifacts import EffectsPayload
from app.schemas.publication_layout import PublicationLayout
from app.schemas.report_publication import (
    CONTEXT_PIN_LIMIT,
    PAYLOAD_BYTES_MAX,
    PUBLICATION_RENDERER_PROFILE,
    REQUIRED_ACKNOWLEDGEMENTS,
    RUN_PIN_LIMIT,
    SOURCE_PIN_LIMIT,
    Acknowledgement,
    ConditionPin,
    ContextPin,
    ManifestCitation,
    ManifestCoverage,
    ManifestWarning,
    PublicationCounts,
    PublicationEvidence,
    PublicationItem,
    PublicationManifest,
    SourcePin,
    SpecPin,
    chart_panels,
    manifest_digest,
    retained_points,
)
from app.schemas.reports import (
    PublicationCitationPin,
    PublicationItemPin,
    PublicationSourceStatus,
    ReportPublicationDetail,
    ReportPublicationPage,
    ReportPublicationRead,
    ReportPublishRequest,
    SourceState,
)
from app.schemas.scientific_queries import QueryRevision
from app.schemas.treatment_comparison_artifacts import TreatmentComparisonPayload
from app.services.artifact_input_pins import catalogue_scope_pins
from app.services.artifacts import (
    compare_input_vector,
    read_input_vector,
    supported_payload,
)
from app.services.attribution import artifact_attribution
from app.services.audit import log_event
from app.services.command_receipts import CommandContext, CommandResult
from app.services.initiating_authority import initiating_authority_fields
from app.services.scientific_catalog import scientific_catalog_fingerprint

_SOURCE_STATES: dict[str, SourceState] = {"fresh": "current", "stale": "newer"}


class PublicationRefused(HTTPException):
    """A typed refusal; the edition, its pins and its audit row are never written."""

    def __init__(self, status_code: int, code: str, **detail) -> None:
        super().__init__(status_code, detail={"code": code, **detail}, headers=NO_STORE)


def assert_human_publisher(actor: Principal) -> None:
    """Require a human session or a development persona.

    Raises:
        HTTPException: 403 ``human_publisher_required`` for any other actor.
    """
    if actor.principal_type != "user" or actor.credential_type not in (None, "session"):
        raise PublicationRefused(403, "human_publisher_required")


@dataclass(frozen=True)
class PinnedItem:
    """One requested pin resolved to its exact, share-locked chain."""

    pin: PublicationItemPin
    artifact: Artifact
    version: ArtifactVersion
    materialization: ArtifactMaterialization
    manifest: ArtifactInputManifest
    edges: list[ArtifactDependency]
    payload: ArtifactPayload
    layout: PublicationLayout = field(default_factory=PublicationLayout)


def resolve_pins(db: Session, workspace_id: UUID, body: ReportPublishRequest) -> list[PinnedItem]:
    """Share-lock the pinned artifacts in identity order and load each exact chain.

    Raises:
        HTTPException: A hidden, foreign or absent artifact or materialization is a
            generic 404; a pin whose chain does not correspond, an archived artifact, a
            definition that is no longer the head or an unsupported payload is 409.
    """
    artifact_ids = sorted({item.artifact_id for item in body.items}, key=str)
    artifacts = {
        row.id: row
        for row in db.scalars(
            select(Artifact)
            .where(Artifact.id.in_(artifact_ids), Artifact.workspace_id == workspace_id)
            .order_by(Artifact.id)
            .with_for_update(read=True)
        ).all()
    }
    materialization_ids = sorted({item.materialization_id for item in body.items}, key=str)
    materializations = {
        row.id: row
        for row in db.scalars(
            select(ArtifactMaterialization).where(
                ArtifactMaterialization.id.in_(materialization_ids),
                ArtifactMaterialization.workspace_id == workspace_id,
            )
        ).all()
    }
    if len(artifacts) != len(artifact_ids) or len(materializations) != len(materialization_ids):
        raise workspace_not_found()
    payloads: dict[UUID, ArtifactPayload] = {}
    for pin in body.items:
        artifact = artifacts[pin.artifact_id]
        materialization = materializations[pin.materialization_id]
        if (
            materialization.artifact_id != pin.artifact_id
            or materialization.version_id != pin.version_id
        ):
            raise PublicationRefused(409, "publication_pin_mismatch", item_key=pin.item_key)
        if artifact.state == "archived":
            raise PublicationRefused(409, "publication_artifact_archived", item_key=pin.item_key)
        if artifact.head_version_id != pin.version_id:
            raise PublicationRefused(
                409, "publication_definition_not_current", item_key=pin.item_key
            )
        if materialization.id not in payloads:
            payload = supported_payload(materialization)
            if payload is None:
                raise PublicationRefused(409, "publication_item_unsupported", item_key=pin.item_key)
            payloads[materialization.id] = payload
    versions = {
        row.id: row
        for row in db.scalars(
            select(ArtifactVersion).where(
                ArtifactVersion.id.in_({item.version_id for item in body.items})
            )
        ).all()
    }
    manifest_ids = {row.input_manifest_id for row in materializations.values()}
    manifests = {
        row.id: row
        for row in db.scalars(
            select(ArtifactInputManifest).where(ArtifactInputManifest.id.in_(manifest_ids))
        ).all()
    }
    edges: dict[UUID, list[ArtifactDependency]] = defaultdict(list)
    for edge in db.scalars(
        select(ArtifactDependency)
        .where(ArtifactDependency.manifest_id.in_(manifest_ids))
        .order_by(ArtifactDependency.manifest_id, ArtifactDependency.ordinal)
    ).all():
        edges[edge.manifest_id].append(edge)
    resolved = []
    for pin in body.items:
        materialization = materializations[pin.materialization_id]
        resolved.append(
            PinnedItem(
                pin=pin,
                artifact=artifacts[pin.artifact_id],
                version=versions[pin.version_id],
                materialization=materialization,
                manifest=manifests[materialization.input_manifest_id],
                edges=edges[materialization.input_manifest_id],
                payload=payloads[materialization.id],
            )
        )
    return resolved


def _coverage(item: PinnedItem) -> ManifestCoverage | None:
    if not isinstance(item.payload, ResponseTablePayload):
        return None
    cells = [cell for row in item.payload.matrix.rows for cell in row.cells]
    with_result = sum(1 for cell in cells if cell.scalar is not None)
    return ManifestCoverage(
        cells=len(cells), cells_with_result=with_result, cells_missing=len(cells) - with_result
    )


def _assert_conspicuous_outcomes(item: PinnedItem) -> None:
    """Refuse an item with nothing to show; a table keeps its missing cells and says so.

    Raises:
        HTTPException: 409 ``publication_item_empty`` for a series item with no
            retained point, a KPI with no eligible result or a treatment comparison
            that draws no value.
    """
    payload = item.payload
    if isinstance(payload, SeriesPayload) and payload.retained_point_count != retained_points(
        payload
    ):
        raise PublicationRefused(409, "publication_item_unsupported", item_key=item.pin.item_key)
    empty = (
        (isinstance(payload, SeriesPayload) and retained_points(payload) == 0)
        or (
            isinstance(payload, KpiPayload)
            and (not payload.has_result or payload.eligible_count == 0 or not payload.contributors)
        )
        or (isinstance(payload, TreatmentComparisonPayload) and not payload.has_drawn_line)
    )
    if empty:
        raise PublicationRefused(409, "publication_item_empty", item_key=item.pin.item_key)


def _citations(item: PinnedItem, by_key: dict[str, PinnedItem]) -> list[ManifestCitation]:
    """Resolve a narrative's citations to the exact evidence the same edition pins.

    Raises:
        HTTPException: 409 ``publication_citation_unresolved`` when the narrative cites
            a materialization the request did not acknowledge, the request acknowledges
            a citation the narrative does not carry, or the cited item now pins other
            evidence than the text was written against and needs an explicit rebind.
    """
    if not isinstance(item.payload, MarkdownPayload):
        if item.pin.citations:
            raise PublicationRefused(
                409, "publication_citation_unresolved", item_key=item.pin.item_key
            )
        return []
    cited = {citation.materialization_id: citation for citation in item.payload.citations}
    acknowledged = {citation.materialization_id for citation in item.pin.citations}
    if set(cited) != acknowledged:
        raise PublicationRefused(409, "publication_citation_unresolved", item_key=item.pin.item_key)
    resolved = []
    for citation in item.pin.citations:
        evidence = by_key[citation.evidence_item_key]
        if evidence.materialization.id != citation.materialization_id:
            raise PublicationRefused(
                409,
                "publication_citation_unresolved",
                item_key=item.pin.item_key,
                evidence_item_key=citation.evidence_item_key,
            )
        frozen = cited[citation.materialization_id]
        resolved.append(
            ManifestCitation(
                evidence_item_key=citation.evidence_item_key,
                artifact_id=frozen.artifact_id,
                version_id=frozen.version_id,
                materialization_id=frozen.materialization_id,
                payload_hash=frozen.payload_hash,
                label=frozen.label,
            )
        )
    return resolved


def _assert_coherent(items: list[PinnedItem]) -> None:
    """Refuse items whose frozen edges disagree about a shared input.

    Raises:
        HTTPException: 409 ``publication_items_incoherent`` naming the identity kinds
            that disagree across items.
    """
    observed: dict[tuple[str, object], set[int | str | UUID | None]] = defaultdict(set)
    for item in items:
        if isinstance(item.payload, EffectsPayload):
            for edge in item.edges:
                if edge.edge_kind == "effects_capture":
                    observed[("analysis_plan", edge.experiment_id)].add(
                        item.payload.analysis_plan_revision
                    )
        units = {item.manifest.id: item.manifest.selection.get("catalogue_units") or {}}
        for edge in item.edges:
            if edge.edge_kind in ("run", "response_result"):
                observed[("run", edge.run_id)].add(edge.data_revision)
            if edge.edge_kind == "experiment":
                observed[("experiment", edge.experiment_id)].add(edge.context_revision)
            if edge.edge_kind == "response_result":
                observed[("response", edge.response_id)].add(edge.spec_version_id)
            if edge.catalogue_scopes is not None:
                for scope, digest in catalogue_scope_pins(edge, units):
                    observed[("catalogue", scope)].add(digest)
            elif edge.catalogue_epoch is not None:
                observed[("catalogue", None)].add(edge.catalogue_epoch)
    conflicts = sorted({kind for (kind, _), values in observed.items() if len(values) > 1})
    if conflicts:
        raise PublicationRefused(409, "publication_items_incoherent", identities=conflicts)


def _manifest_item(
    position: int,
    item: PinnedItem,
    citations: list[ManifestCitation],
    author: ArtifactAttribution,
) -> PublicationItem:
    materialization = item.materialization
    return PublicationItem(
        position=position,
        item_key=item.pin.item_key,
        artifact_id=item.artifact.id,
        version_id=item.version.id,
        materialization_id=materialization.id,
        kind=item.artifact.kind,
        title=item.version.title,
        caption=item.pin.caption,
        layout=item.layout,
        definition_hash=item.version.definition_hash,
        payload_hash=materialization.payload_hash,
        presentation_hash=materialization.presentation_hash,
        input_vector_hash=materialization.input_vector_hash,
        payload=item.payload,
        warnings=[
            ManifestWarning(
                code=warning["code"],
                message=warning["message"],
                item_key=item.pin.item_key,
                detail=warning.get("detail", {}),
            )
            for warning in materialization.warnings
        ],
        captured_renderer_profile=materialization.renderer_profile,
        captured_renderer_build=materialization.renderer_build,
        captured_at=materialization.captured_at,
        input_manifest_id=item.manifest.id,
        author=author,
        authorship="human" if item.version.principal_type == "user" else "agent",
        citations=citations,
        coverage=_coverage(item),
    )


def _evidence(
    db: Session, workspace_id: UUID, items: list[PinnedItem], catalogue_epoch: int
) -> PublicationEvidence:
    """Assemble the shared cohort, context, conditions, specs and sources from the pins.

    A KPI has no matrix row and no data source edge, so its contributors supply the
    conditions they froze at capture and their scalar manifests supply the original
    uploads.

    Raises:
        HTTPException: 409 ``publication_source_unverified`` when a pinned source has
            no recorded digest; the edition would otherwise cite evidence it cannot name.
            413 ``publication_too_large`` when the items together pin too many runs,
            experiments or sources.
    """
    runs: dict[UUID, int] = {}
    experiments: dict[UUID, int] = {}
    spec_versions: set[UUID] = set()
    sources: dict[UUID, str | None] = {}
    conditions: dict[UUID, ConditionPin] = {}
    scalar_manifests: set[UUID] = set()
    for item in items:
        for edge in item.edges:
            if edge.run_id is not None and edge.data_revision is not None:
                runs[edge.run_id] = edge.data_revision
            if edge.experiment_id is not None and edge.context_revision is not None:
                experiments[edge.experiment_id] = edge.context_revision
            if edge.spec_version_id is not None:
                spec_versions.add(edge.spec_version_id)
            if (
                isinstance(item.payload, (ResponseTablePayload, EffectsPayload))
                and edge.scientific_input_manifest_id
            ):
                scalar_manifests.add(edge.scientific_input_manifest_id)
            if edge.data_source_id is not None:
                sources[edge.data_source_id] = edge.source_sha256
        if isinstance(item.payload, ResponseTablePayload):
            for row in item.payload.matrix.rows:
                if row.unit is not None:
                    conditions[row.id] = ConditionPin(
                        run_id=row.id,
                        sample_role=row.unit.sample_role,
                        block_label=row.unit.block_label,
                    )
        if isinstance(item.payload, KpiPayload):
            for contributor in item.payload.contributors:
                scalar_manifests.add(contributor.input_manifest_id)
                if contributor.sample_role is not None:
                    conditions[contributor.run_id] = ConditionPin(
                        run_id=contributor.run_id,
                        sample_role=contributor.sample_role,
                        block_label=contributor.block_label,
                    )
    if scalar_manifests:
        for data_source_id, sha256 in db.execute(
            select(ScientificManifestSource.data_source_id, ScientificManifestSource.sha256).where(
                ScientificManifestSource.manifest_id.in_(scalar_manifests),
                ScientificManifestSource.workspace_id == workspace_id,
                ScientificManifestSource.role == "original_upload",
            )
        ):
            sources[data_source_id] = sha256
    for budget, pins, limit in (
        ("runs", runs, RUN_PIN_LIMIT),
        ("experiments", experiments, CONTEXT_PIN_LIMIT),
        ("sources", sources, SOURCE_PIN_LIMIT),
    ):
        if len(pins) > limit:
            raise PublicationRefused(413, "publication_too_large", budget=budget, used=len(pins))
    source_pins = []
    unverified = []
    for source in sorted(sources, key=str):
        digest = sources[source]
        if digest is None:
            unverified.append(str(source))
        else:
            source_pins.append(SourcePin(data_source_id=source, source_sha256=digest))
    if unverified:
        raise PublicationRefused(409, "publication_source_unverified", data_source_ids=unverified)
    specs = (
        db.scalars(
            select(ExperimentResponseSpecVersion)
            .where(ExperimentResponseSpecVersion.id.in_(spec_versions))
            .order_by(ExperimentResponseSpecVersion.id)
        ).all()
        if spec_versions
        else []
    )
    return PublicationEvidence(
        runs=[
            QueryRevision(run_id=run_id, data_revision=str(revision))
            for run_id, revision in sorted(runs.items(), key=lambda pair: str(pair[0]))
        ],
        catalogue_epoch=str(catalogue_epoch),
        catalog_fingerprint=scientific_catalog_fingerprint(db),
        experiments=[
            ContextPin(experiment_id=experiment_id, context_revision=str(revision))
            for experiment_id, revision in sorted(
                experiments.items(), key=lambda pair: str(pair[0])
            )
        ],
        conditions=[conditions[run_id] for run_id in sorted(conditions, key=str)],
        specs=[
            SpecPin(
                response_id=spec.response_id,
                spec_version_id=spec.id,
                spec_digest=spec.spec_digest,
                method=spec.method,
            )
            for spec in specs
        ],
        sources=source_pins,
    )


def _board_pins(db: Session, board: Board, reviewed: list[PinnedItem]) -> list[PinnedItem]:
    placed = db.scalars(
        select(BoardItem).where(BoardItem.board_id == board.id).order_by(BoardItem.position)
    ).all()
    by_key = {item.pin.item_key: item for item in reviewed}
    if {item.item_key for item in placed} != set(by_key):
        raise PublicationRefused(409, "publication_pin_mismatch")
    citations: dict[UUID, list[PublicationCitationPin]] = defaultdict(list)
    for citation in db.scalars(
        select(BoardCitation)
        .where(BoardCitation.board_id == board.id)
        .order_by(BoardCitation.item_id, BoardCitation.ordinal)
    ).all():
        citations[citation.item_id].append(
            PublicationCitationPin(
                evidence_item_key=citation.evidence_item_key,
                materialization_id=citation.cited_materialization_id,
            )
        )
    ordered = []
    for placed_item in placed:
        item = by_key[placed_item.item_key]
        shown = (
            placed_item.pinned_materialization_id
            if placed_item.binding == "pinned"
            else item.artifact.head_materialization_id
        )
        if placed_item.artifact_id != item.pin.artifact_id or shown != item.pin.materialization_id:
            raise PublicationRefused(409, "publication_pin_mismatch", item_key=item.pin.item_key)
        saved_citations = citations[placed_item.id]
        if {(c.evidence_item_key, c.materialization_id) for c in saved_citations} != {
            (c.evidence_item_key, c.materialization_id) for c in item.pin.citations
        }:
            raise PublicationRefused(
                409, "publication_citation_unresolved", item_key=item.pin.item_key
            )
        ordered.append(
            replace(
                item,
                layout=PublicationLayout.model_validate(placed_item.layout),
                pin=item.pin.model_copy(
                    update={
                        "caption": placed_item.caption,
                        "citations": saved_citations,
                    }
                ),
            )
        )
    return ordered


def _next_edition(db: Session, board_id: UUID) -> int:
    """Serialize edition ordinals while publishers share-lock the board revision."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:board, 0))"),
        {"board": str(board_id)},
    )
    latest = db.execute(
        select(func.coalesce(func.max(ReportPublication.edition_number), 0)).where(
            ReportPublication.board_id == board_id
        )
    ).scalar_one()
    return int(latest) + 1


def publish(
    db: Session,
    context: CommandContext,
    *,
    board_id: UUID,
    precondition: str | None,
    body: ReportPublishRequest,
) -> CommandResult:
    """Freeze exactly the reviewed pins as one edition, or write nothing at all.

    Lock order: the board row, edition ordinal advisory lock, pinned artifacts, then
    what the shared input vector read share-locks in its own order — runs, studies,
    responses with their newest spec versions, cited artifacts and finally the catalogue epoch.

    Raises:
        HTTPException: 403 for a non-human publisher; 404 for a hidden pin; 409
            ``publication_inputs_changed`` when a pinned run, study, response spec or
            the catalogue moved, and the other 409 codes for a pin that does not
            correspond, is stale by definition, is empty or is incoherent with another
            item; 413 ``publication_too_large`` when a budget is exceeded.
    """
    assert_human_publisher(context.actor)
    workspace_id = context.workspace_id
    board = db.scalar(
        select(Board)
        .where(Board.id == board_id, Board.workspace_id == workspace_id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if board is None:
        raise workspace_not_found()
    assert_record_revision("board", board.id, board.record_revision, precondition)
    if board.state == "archived":
        raise PublicationRefused(409, "board_archived")
    board_revision = board.record_revision
    edition_number = _next_edition(db, board_id)
    items = _board_pins(db, board, resolve_pins(db, workspace_id, body))
    by_key = {item.pin.item_key: item for item in items}
    for item in items:
        _assert_conspicuous_outcomes(item)
    citations = {item.pin.item_key: _citations(item, by_key) for item in items}
    panels = sum(chart_panels(item.payload) for item in items)
    plotted_points = sum(retained_points(item.payload) for item in items)
    payload_bytes = sum(item.materialization.payload_bytes for item in items)
    for budget, used, limit in (
        ("chart_panels", panels, REPORT_CHART_PANEL_LIMIT),
        ("retained_points", plotted_points, REPORT_RETAINED_POINT_LIMIT),
        ("payload_bytes", payload_bytes, PAYLOAD_BYTES_MAX),
    ):
        if used > limit:
            raise PublicationRefused(413, "publication_too_large", budget=budget, used=used)
    _assert_coherent(items)
    every_edge = [edge for item in items for edge in item.edges]
    current = read_input_vector(db, workspace_id, every_edge, lock=True)
    for item in items:
        state, reasons = compare_input_vector(item.edges, current)
        if state != "fresh":
            raise PublicationRefused(
                409, "publication_inputs_changed", item_key=item.pin.item_key, reasons=reasons
            )

    publication_id = uuid4()
    published_at = transaction_now(db)
    publisher_identity = initiating_authority_fields(context.actor)
    publisher = ArtifactAttribution(
        principal_id=publisher_identity["principal_id"],
        principal_type=publisher_identity["principal_type"],
        actor_name=publisher_identity["actor_name"],
        credential_kind=publisher_identity["credential_kind"],
    )
    manifest_items = []
    authors: dict[tuple[UUID, str], ArtifactAttribution] = {}
    for position, item in enumerate(items):
        author = artifact_attribution(item.version)
        authors.setdefault((author.principal_id, author.credential_kind), author)
        manifest_items.append(_manifest_item(position, item, citations[item.pin.item_key], author))
    manifest = PublicationManifest(
        publication_id=publication_id,
        workspace_id=workspace_id,
        board_id=board_id,
        board_revision=board_revision,
        edition=edition_number,
        title=board.title,
        items=manifest_items,
        evidence=_evidence(db, workspace_id, items, current.catalogue_epoch),
        counts=PublicationCounts(
            items=len(items),
            chart_panels=panels,
            retained_points=plotted_points,
            payload_bytes=payload_bytes,
            warnings=sum(len(entry.warnings) for entry in manifest_items),
        ),
        warnings=[],
        acknowledgements=[
            Acknowledgement(
                subject=subject, acknowledged_by=publisher, acknowledged_at=published_at
            )
            for subject in sorted(REQUIRED_ACKNOWLEDGEMENTS)
        ],
        authors=list(authors.values()),
        publisher=publisher,
        published_at=published_at,
        renderer_profile=PUBLICATION_RENDERER_PROFILE,
    )
    document = manifest.model_dump(mode="json")
    publication = ReportPublication(
        id=publication_id,
        workspace_id=workspace_id,
        board_id=board_id,
        board_revision=board_revision,
        edition_number=edition_number,
        title=board.title,
        item_count=len(items),
        chart_panel_count=panels,
        retained_point_count=plotted_points,
        catalogue_epoch=current.catalogue_epoch,
        manifest=document,
        manifest_bytes=len(canonical_bytes(document, ARTIFACT_V1)),
        manifest_hash=manifest_digest(manifest),
        renderer_profile=PUBLICATION_RENDERER_PROFILE,
        acknowledged_narrative=True,
        acknowledged_sources=True,
        acknowledged_warnings=True,
        acknowledged_pins=True,
        receipt_id=context.receipt_id,
        published_at=published_at,
        **publisher_identity,
    )
    db.add(publication)
    db.flush()
    db.add_all(
        ReportPublicationItem(
            publication_id=publication_id,
            ordinal=entry.position,
            workspace_id=workspace_id,
            item_key=entry.item_key,
            artifact_id=entry.artifact_id,
            version_id=entry.version_id,
            materialization_id=entry.materialization_id,
            input_manifest_id=entry.input_manifest_id,
            kind=entry.kind,
            definition_hash=entry.definition_hash,
            payload_hash=entry.payload_hash,
            presentation_hash=entry.presentation_hash,
            input_vector_hash=entry.input_vector_hash,
            payload_bytes=by_key[entry.item_key].materialization.payload_bytes,
            retained_point_count=retained_points(entry.payload),
            caption=entry.caption,
            layout=entry.layout.model_dump(mode="json"),
        )
        for entry in manifest_items
    )
    db.flush()
    db.add_all(
        ReportPublicationCitation(
            publication_id=publication_id,
            narrative_item_key=entry.item_key,
            ordinal=ordinal,
            workspace_id=workspace_id,
            evidence_item_key=citation.evidence_item_key,
            cited_artifact_id=citation.artifact_id,
            cited_version_id=citation.version_id,
            cited_materialization_id=citation.materialization_id,
            cited_payload_hash=citation.payload_hash,
            label=citation.label,
        )
        for entry in manifest_items
        for ordinal, citation in enumerate(entry.citations)
    )
    db.flush()
    log_event(
        db,
        ctx=context.audit,
        action=AuditAction.CREATE,
        target_type=TargetType.REPORT_PUBLICATION,
        target_id=str(publication_id),
        after={
            "board_id": str(board_id),
            "board_revision": board_revision,
            "edition_number": edition_number,
            "item_count": len(items),
            "manifest_hash": publication.manifest_hash,
        },
        workspace_id=workspace_id,
        strict=True,
    )
    return CommandResult(
        status_code=201,
        result_kind="report_publication",
        result_id=publication_id,
        record_revision=1,
        context_revision=None,
    )


def visible_publication(db: Session, workspace_id: UUID, publication_id: UUID) -> ReportPublication:
    """Return one edition this workspace owns, or a generic not-found.

    Raises:
        HTTPException: The edition is hidden, foreign or absent (404).
    """
    row = db.scalar(
        select(ReportPublication).where(
            ReportPublication.id == publication_id,
            ReportPublication.workspace_id == workspace_id,
        )
    )
    if row is None:
        raise workspace_not_found()
    return row


def source_status(
    db: Session, workspace_id: UUID, publications: list[ReportPublication]
) -> dict[UUID, PublicationSourceStatus]:
    """Compare every pinned edge and head to current identities, in grouped reads.

    Only bounded indexed lookups are used: artifact heads, run and study revisions, the
    newest response spec versions and the single-row catalogue epoch. Nothing is
    re-read from an observation table and nothing is refreshed.
    """
    if not publications:
        return {}
    items = list(
        db.scalars(
            select(ReportPublicationItem).where(
                ReportPublicationItem.publication_id.in_({row.id for row in publications})
            )
        ).all()
    )
    heads = {
        row.id: (row.head_version_id, row.head_materialization_id)
        for row in db.execute(
            select(Artifact.id, Artifact.head_version_id, Artifact.head_materialization_id).where(
                Artifact.id.in_({item.artifact_id for item in items})
            )
        ).all()
    }
    edges: dict[UUID, list[ArtifactDependency]] = defaultdict(list)
    every_edge = list(
        db.scalars(
            select(ArtifactDependency)
            .where(ArtifactDependency.manifest_id.in_({item.input_manifest_id for item in items}))
            .order_by(ArtifactDependency.manifest_id, ArtifactDependency.ordinal)
        ).all()
    )
    for edge in every_edge:
        edges[edge.manifest_id].append(edge)
    current = read_input_vector(db, workspace_id, every_edge)
    grouped: dict[UUID, list[ReportPublicationItem]] = defaultdict(list)
    for item in items:
        grouped[item.publication_id].append(item)
    reported = {}
    for publication in publications:
        pinned = grouped[publication.id]
        state, reasons = compare_input_vector(
            [edge for item in pinned for edge in edges[item.input_manifest_id]], current
        )
        reported[publication.id] = PublicationSourceStatus(
            source_state=_SOURCE_STATES.get(state, "unavailable"),
            definition_state=(
                "newer"
                if any(heads[item.artifact_id][0] != item.version_id for item in pinned)
                else "current"
            ),
            evidence_state=(
                "newer"
                if any(heads[item.artifact_id][1] != item.materialization_id for item in pinned)
                else "current"
            ),
            reasons=reasons,
        )
    return reported


def _publication_read(
    row: ReportPublication, status: PublicationSourceStatus
) -> ReportPublicationRead:
    return ReportPublicationRead(
        id=row.id,
        board_id=row.board_id,
        board_revision=row.board_revision,
        edition_number=row.edition_number,
        title=row.title,
        item_count=row.item_count,
        chart_panel_count=row.chart_panel_count,
        retained_point_count=row.retained_point_count,
        catalogue_epoch=row.catalogue_epoch,
        manifest_bytes=row.manifest_bytes,
        manifest_hash=row.manifest_hash,
        renderer_profile=row.renderer_profile,
        publisher=artifact_attribution(row),
        published_at=row.published_at,
        source_status=status,
    )


def read_publications(
    db: Session,
    actor: Principal,
    *,
    limit: int,
    cursor: str | None,
    board_id: UUID | None,
    search: str | None,
) -> ReportPublicationPage:
    """List this workspace's editions newest first behind a stable scoped cursor."""
    workspace_id = active_workspace(actor).id
    scope = f"report-publications:{workspace_id}:{board_id or 'all'}"
    statement = (
        select(ReportPublication)
        .options(defer(ReportPublication.manifest, raiseload=True))
        .where(ReportPublication.workspace_id == workspace_id)
    )
    if board_id is not None:
        statement = statement.where(ReportPublication.board_id == board_id)
    statement, scope = search_keyset(statement, scope, ReportPublication.title, search)
    page, next_cursor = keyset_page(
        db,
        statement,
        scope=scope,
        cursor=cursor,
        limit=limit,
        moment=ReportPublication.published_at,
        identity=ReportPublication.id,
    )
    reported = source_status(db, workspace_id, page)
    return ReportPublicationPage(
        items=[_publication_read(row, reported[row.id]) for row in page],
        next_cursor=next_cursor,
    )


def read_publication(
    db: Session, actor: Principal, publication_id: UUID
) -> ReportPublicationDetail:
    """Read one edition and its stored manifest; nothing is redrawn from current science."""
    workspace_id = active_workspace(actor).id
    row = visible_publication(db, workspace_id, publication_id)
    if canonical_digest(row.manifest, ARTIFACT_V1) != row.manifest_hash:
        raise Refusal(RefusalKind.FAILED, "publication_manifest_hash_mismatch", headers=NO_STORE)
    status = source_status(db, workspace_id, [row])[row.id]
    return ReportPublicationDetail(
        publication=_publication_read(row, status), manifest=row.manifest
    )
