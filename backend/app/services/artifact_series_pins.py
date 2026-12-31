"""Pins shared by the artifact kinds that read native series: catalogue scopes and sources."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.kernel.refusals import Refusal, RefusalKind
from app.kernel.wire import NO_STORE
from app.models.domain import AcquisitionSourceSegment, ArtifactEdgeKind, DataSource
from app.schemas.series import SourceEvidence
from app.services.artifact_input_pins import CatalogueUnits
from app.services.response_input_digests import ResponseCatalogue


@dataclass(frozen=True)
class CataloguePins:
    """The catalogue inputs of the read metrics, digested by metric with the units they cover."""

    digests: dict[UUID, str]
    units: CatalogueUnits

    def scopes(self, metric_ids: Iterable[UUID]) -> dict[str, str]:
        """Return the digests a run edge pins for the metrics read from that run."""
        return {str(metric_id): self.digests[metric_id] for metric_id in metric_ids}


def pin_catalogue(db: Session, metric_units: Mapping[UUID, set[UUID]]) -> CataloguePins:
    """Digest each metric's catalogue rows with the unit trees its readings used."""
    digests = {}
    if metric_units:
        catalogue = ResponseCatalogue.load(db)
        for metric_id, units in metric_units.items():
            digest = catalogue.metric_scope(metric_id, units)
            assert digest is not None
            digests[metric_id] = digest
    return CataloguePins(
        digests,
        {str(metric_id): sorted(map(str, units)) for metric_id, units in metric_units.items()},
    )


@dataclass(frozen=True)
class AcquisitionPins:
    """Edges for the read acquisitions and for the sources they were parsed from."""

    edges: list[dict[str, Any]]
    sources: list[SourceEvidence]
    source_ids: dict[UUID, list[UUID]]


def pin_acquisitions(
    db: Session, workspace_id: UUID, acquisitions: Iterable[tuple[UUID, UUID]]
) -> AcquisitionPins:
    """Pin acquisitions, given as ``(acquisition_id, run_id)``, and their retained sources.

    A pinned source always carries its retained checksum: a source-backed series whose
    source was never digested cannot be published as verified evidence, so preparation
    refuses it rather than saving an unverifiable pin. Manually entered observations pin
    no source and carry their own entry identity in the payload instead.

    Raises:
        Refusal: A consumed source has no retained checksum.
    """
    ordered = sorted(set(acquisitions), key=lambda pair: str(pair[0]))
    if not ordered:
        return AcquisitionPins([], [], {})
    edges: list[dict[str, Any]] = [
        {
            "edge_kind": ArtifactEdgeKind.ACQUISITION.value,
            "run_id": run_id,
            "acquisition_id": acquisition_id,
        }
        for acquisition_id, run_id in ordered
    ]
    segment = AcquisitionSourceSegment
    rows = db.execute(
        select(segment.acquisition_id, DataSource.id, DataSource.checksum)
        .join(DataSource, segment.data_source_id == DataSource.id)
        .where(
            segment.acquisition_id.in_([acquisition_id for acquisition_id, _ in ordered]),
            segment.workspace_id == workspace_id,
        )
        .distinct()
        .order_by(DataSource.id, segment.acquisition_id)
    ).all()
    checksums: dict[UUID, str] = {}
    source_ids: dict[UUID, list[UUID]] = {acquisition_id: [] for acquisition_id, _ in ordered}
    for acquisition_id, source_id, checksum in rows:
        if checksum is None:
            raise Refusal(RefusalKind.INVALID, "artifact_source_unverified", headers=NO_STORE)
        checksums[source_id] = checksum
        source_ids[acquisition_id].append(source_id)
    edges.extend(
        {
            "edge_kind": ArtifactEdgeKind.DATA_SOURCE.value,
            "data_source_id": source_id,
            "source_sha256": checksum,
        }
        for source_id, checksum in checksums.items()
    )
    return AcquisitionPins(
        edges,
        [
            SourceEvidence(data_source_id=source_id, sha256=checksum)
            for source_id, checksum in checksums.items()
        ],
        source_ids,
    )
