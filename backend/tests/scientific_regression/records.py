"""Exact comparable scientific records with explicit identity and field treatment."""

import hashlib
import json
from uuid import UUID

from app.schemas.retained_inputs import (
    RetainedManifestContext,
    RetainedObservation,
    RetainedPlanIdentity,
    RetainedScalarResult,
    RetainedSourceReference,
)
from tests.scientific_regression.profile import Closed

CLASSIFICATION = {
    RetainedPlanIdentity: {
        "science": "schema_version reviewer reviewed_at consumed_approval",
        "identity": "",
        "metadata": "plan_digest catalogue_digest",
    },
    RetainedSourceReference: {
        "science": "role sha256 byte_length",
        "identity": "data_source_id uploaded_file_id",
        "metadata": "original_storage_key storage_key provenance_chunk_ordinal",
    },
    RetainedScalarResult: {
        "science": "method outcome accounting value reason origin_ids tie_count time_hours event_time_hours distance_hours censoring reporting_limit evaluator_version fit titer_basis titer_partners calculated",
        "identity": "run_id",
        "metadata": "implementation_digest",
    },
    RetainedManifestContext: {
        "science": "schema_version run_origin_ts_utc run_origin_kind spec metric units acquisition acquisition_reason eligible_acquisition_count output_unit_reason window selected_count resolver_exclusions censoring_bounds result plan rate partner_acquisition partner_approval",
        "identity": "workspace_id run_id",
        "metadata": "run_revision catalogue_fingerprint catalogue_epoch runtime_python runtime_implementation resolver_implementation_digest reservation_id choices",
    },
    RetainedObservation: {
        "science": "schema_version kind origin reported_value normalized_value canonical_value output_value native_time_hours evaluation_time_hours timestamp_utc quality nonnumeric_kind value_text exclusion metric_version assay_method unit_resolution unit_evidence unit_review titer_partner input_key sample_code censoring censoring_limit",
        "identity": "assay_result_id acquisition_id metric_mapping_id sample_id data_source_id source_unit_id canonical_unit_id",
        "metadata": "ingestion_job_id",
    },
}


# No retained result is computed from the classification, so it is not science here.
METRIC_METADATA_FIELDS = {
    "created_at",
    "updated_at",
    "name",
    "description",
    "quantity_kind",
    "species",
    "reported_as",
}
METRIC_SCIENCE_FIELDS = set(
    "id code default_unit_id data_type valid_range_min valid_range_max quality_rules metadata_schema alternative_names method basis wavelength assay_type is_timeseries measurement_category is_active is_reviewed analysis_role current_version".split()
)


def metric_science(record):
    if set(record) != METRIC_METADATA_FIELDS | METRIC_SCIENCE_FIELDS:
        raise ValueError("unclassified retained metric fields")
    return {key: value for key, value in record.items() if key in METRIC_SCIENCE_FIELDS}


class ComparableRecord(Closed):
    schema_version: int = 1
    case: str
    sources: tuple[dict, ...]
    ingestion: dict
    catalogue: dict
    responses: dict[str, dict]
    reads: dict


def check_classification(model, classification=None):
    groups = classification or CLASSIFICATION[model]
    fields = [field for group in groups.values() for field in group.split()]
    if len(fields) != len(set(fields)) or set(fields) != set(model.model_fields):
        raise ValueError(
            f"unclassified or repeated {model.__name__} fields: {set(model.model_fields) ^ set(fields)}"
        )


def science_fields(model, record):
    optional = {
        RetainedManifestContext: {
            "rate",
            "censoring_bounds",
            "partner_acquisition",
            "partner_approval",
        },
        RetainedScalarResult: {
            "fit",
            "titer_basis",
            "titer_partners",
            "calculated",
            "censoring",
            "reporting_limit",
        },
        RetainedObservation: {
            "titer_partner",
            "input_key",
            "sample_code",
            "censoring",
            "censoring_limit",
        },
    }.get(model, set())
    return {
        key: record[key]
        for key in CLASSIFICATION[model]["science"].split()
        if key not in optional or key in record
    }


def canonical_observation(observation, fingerprints, identities):
    record = observation.model_dump(mode="json", exclude={"ingestion_job_id"})
    evidence = record["unit_evidence"]
    if evidence is not None and "catalogue_fingerprint" in evidence:
        assert evidence["catalogue_fingerprint"] == fingerprints[evidence["metric_id"]]
        evidence["catalogue_fingerprint"] = "current-catalogue:captured-in-context"
    return identities.canonical(record)


class Identities:
    def __init__(self):
        self.values = {}
        self.reverse = {}

    def add(self, identity, stable):
        identity = str(identity)
        if identity in self.values and self.values[identity] != stable:
            raise ValueError(f"conflicting lineage for {identity}")
        if stable in self.reverse and self.reverse[stable] != identity:
            raise ValueError(f"ambiguous origin mapping: {stable}")
        self.values[identity] = stable
        self.reverse[stable] = identity

    def canonical(self, value):
        if isinstance(value, UUID):
            value = str(value)
        if isinstance(value, str):
            if value in self.values:
                return self.values[value]
            try:
                UUID(value)
            except ValueError:
                return value
            raise ValueError(f"missing lineage identity: {value}")
        if isinstance(value, float):
            from app.schemas.retained_numbers import RetainedNumber

            return RetainedNumber.encode(value).model_dump(mode="json")
        if isinstance(value, dict):
            return {key: self.canonical(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.canonical(item) for item in value]
        return value


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()
