"""Registered record producers, keyed by the ``parser_version`` each one implements."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.core.ambr.producer import Ambr250Producer
from app.core.cedex_bio_ht import CedexBioHtReader, CedexBioHtV1Reader
from app.core.csv_processor import CSVProcessor
from app.core.nucleoview import NucleoViewReader, NucleoViewV1Reader
from app.core.profiled_samples import ProfiledSamplesReader, ProfiledSamplesV1Reader
from app.core.profiled_table import ProfiledTableProducer, ProfiledTableV1Producer
from app.core.record_producers import OriginKind, RecordProducer, SampleReader
from app.core.source_interpretation import SourceInterpretation
from app.core.vi_cell_xr import ViCellXrReader, ViCellXrV1Reader

_PRODUCER_TYPES = (CSVProcessor, Ambr250Producer, ProfiledTableProducer, ProfiledTableV1Producer)
_SAMPLE_READER_TYPES = (
    ProfiledSamplesReader,
    ProfiledSamplesV1Reader,
    CedexBioHtReader,
    CedexBioHtV1Reader,
    ViCellXrReader,
    ViCellXrV1Reader,
    NucleoViewReader,
    NucleoViewV1Reader,
)
_PRODUCERS: dict[str, type[RecordProducer]] = {
    producer.parser_version: producer for producer in _PRODUCER_TYPES
}
_SAMPLE_READERS: dict[str, type[SampleReader]] = {
    reader.parser_version: reader for reader in _SAMPLE_READER_TYPES
}
_TIMESTAMP_POLICIES: dict[str, str] = {
    implementation.parser_version: implementation.timestamp_policy
    for implementation in (*_PRODUCER_TYPES, *_SAMPLE_READER_TYPES)
}


def is_current(interpretation: SourceInterpretation) -> bool:
    """Return whether a registered producer or reader implements this exact profile."""
    declared = _TIMESTAMP_POLICIES.get(interpretation.parser_version)
    return declared == interpretation.timestamp_policy


def sample_reader_type(interpretation: SourceInterpretation) -> type[SampleReader] | None:
    """Return the assay reader registered for an interpretation, or None for the plain CSV."""
    return _SAMPLE_READERS.get(interpretation.parser_version)


def record_producer_type(interpretation: SourceInterpretation) -> type[RecordProducer]:
    """Return the registered producer class for a stored source interpretation.

    Raises:
        ValueError: If no registered producer implements the interpretation.
    """
    producer = _PRODUCERS.get(interpretation.parser_version)
    if producer is None or not is_current(interpretation):
        raise ValueError(
            "No record producer implements parser profile "
            f"{interpretation.parser_version!r}/{interpretation.timestamp_policy!r}"
        )
    return producer


def record_producer(
    db: Session,
    interpretation: SourceInterpretation,
    origin_ts_utc: datetime | None,
    origin_kind: OriginKind | None,
) -> RecordProducer:
    """Build the registered producer for a stored source interpretation.

    Raises:
        ValueError: If no registered producer implements the interpretation.
    """
    return record_producer_type(interpretation).for_interpretation(
        db, interpretation, origin_ts_utc, origin_kind
    )
