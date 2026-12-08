"""Check the fixed portion of retained records against the reservation allowances."""

from datetime import datetime, timedelta, timezone
from sys import float_info
from typing import get_args
from uuid import UUID

from app.core.digests import ASCII_COMPACT_FINITE, canonical_bytes
from app.schemas.retained_inputs import ResolverReason, RetainedObservation, RetainedProvenance
from app.schemas.retained_numbers import RetainedNumber
from app.schemas.scientific_specs import TiterPartner
from app.schemas.series import ManualObservationOrigin, SourceCellOrigin
from app.services.retained_reservation import OBSERVATION_BYTES, PROVENANCE_BYTES

IDENTITY = UUID(int=2**128 - 1)


def _line_bytes(payload):
    return len(canonical_bytes(payload, ASCII_COMPACT_FINITE) + b"\n")


def test_fixed_observation_fields_fit_the_reservation():
    longest_number = RetainedNumber.encode(-float_info.max)
    assay = RetainedObservation(
        assay_result_id=IDENTITY,
        acquisition_id=IDENTITY,
        origin=ManualObservationOrigin(kind="manual_entry", entry_id=IDENTITY),
        reported_value=longest_number,
        normalized_value=longest_number,
        canonical_value=longest_number,
        output_value=longest_number,
        native_time_hours=longest_number,
        evaluation_time_hours=longest_number,
        timestamp_utc=datetime.max.replace(tzinfo=timezone(-timedelta(hours=23, minutes=59))),
        quality="suspect",
        nonnumeric_kind="text",
        value_text=None,
        exclusion=None,
        metric_mapping_id=None,
        sample_id=IDENTITY,
        assay_method=None,
        ingestion_job_id=IDENTITY,
        data_source_id=IDENTITY,
        metric_version=-(2**31),
        source_unit_id=IDENTITY,
        canonical_unit_id=IDENTITY,
        unit_resolution=None,
        unit_evidence=None,
        unit_review=None,
    )
    titer = assay.model_copy(
        update={
            "titer_partner": TiterPartner(
                sample_id=IDENTITY,
                sample_code=None,
                assay_result_id=IDENTITY,
                value=-float_info.max,
            ),
        }
    )
    censored = titer.model_copy(
        update={
            "exclusion": "result_censored",
            "output_value": None,
            "censoring": "right",
            "censoring_limit": longest_number,
        }
    )
    balance = assay.model_copy(update={"input_key": "", "sample_code": "", "censoring": "left"})
    channel = assay.model_copy(
        update={
            "assay_result_id": None,
            "sample_id": None,
            "origin": SourceCellOrigin(
                kind="source_cell", data_source_id=IDENTITY, row_index=2**31 - 1, column_name="x"
            ),
            "metric_mapping_id": IDENTITY,
            "nonnumeric_kind": None,
            "input_key": "",
        }
    )

    # The assay estimate charges its entire origin from the proof. The channel estimate
    # charges only the column label, so retain the rest of that origin's encoding.
    longest_exclusion = max(get_args(ResolverReason), key=len)
    excluded = titer.model_copy(update={"exclusion": longest_exclusion, "output_value": None})
    assay_sizes = [
        _line_bytes(record.model_dump(mode="json") | {"origin": None})
        for record in (titer, balance, excluded)
    ]
    channel_size = _line_bytes(channel.model_dump(mode="json")) - 1
    censored_size = _line_bytes(censored.model_dump(mode="json") | {"origin": None})

    assert max(*assay_sizes, channel_size) <= censored_size == 1436 <= OBSERVATION_BYTES


def test_fixed_provenance_fields_fit_the_reservation():
    # Source and upload rows are charged whole. A missing upload still contributes null.
    source = RetainedProvenance(
        category="source",
        identity=IDENTITY,
        facts={
            "source": None,
            "uploaded_file": None,
            "retained_state": "retained_source_unavailable",
        },
    )
    mapping = RetainedProvenance(category="normalization_mapping", identity=IDENTITY, facts={})

    largest = max(_line_bytes(record.model_dump(mode="json")) for record in (source, mapping))
    assert largest == 203 <= PROVENANCE_BYTES
