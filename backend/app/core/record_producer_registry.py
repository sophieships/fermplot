"""Registered record producers, keyed by the ``parser_version`` each one implements."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.core.ambr.producer import Ambr250Producer
from app.core.csv_processor import CSVProcessor
from app.core.profiled_samples import ProfiledSamplesReader
from app.core.profiled_table import ProfiledTableProducer
from app.core.record_producers import OriginKind, RecordProducer, SampleReader
from app.core.source_interpretation import SourceInterpretation

_PRODUCERS: dict[str, type[RecordProducer]] = {
    producer.parser_version: producer
    for producer in (CSVProcessor, Ambr250Producer, ProfiledTableProducer)
}
_SAMPLE_READERS: dict[str, type[SampleReader]] = {
    reader.parser_version: reader for reader in (ProfiledSamplesReader,)
}


def declared_timestamp_policy(parser_version: str) -> str | None:
    """Return the timestamp policy the producer or reader for ``parser_version`` declares."""
    producer = _PRODUCERS.get(parser_version) or _SAMPLE_READERS.get(parser_version)
    return producer.timestamp_policy if producer is not None else None


def sample_reader_type(interpretation: SourceInterpretation) -> type[SampleReader] | None:
    """Return the assay reader registered for an interpretation, or None for the plain CSV."""
    return _SAMPLE_READERS.get(interpretation.parser_version)


def record_producer_type(interpretation: SourceInterpretation) -> type[RecordProducer]:
    """Return the registered producer class for a stored source interpretation.

    Raises:
        ValueError: If no registered producer implements the interpretation.
    """
    producer = _PRODUCERS.get(interpretation.parser_version)
    if producer is None or not interpretation.is_current:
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
