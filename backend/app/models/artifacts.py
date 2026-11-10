"""Immutable artifact definitions, evidence dependencies and materialization control models."""

import uuid
from datetime import datetime
from typing import Any

from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.sql import text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.payload_limits import ARTIFACT_SPEC_BYTES
from app.core.payload_limits import SCIENTIFIC_PAYLOAD_BYTES as ARTIFACT_PAYLOAD_BYTES
from app.models.base import Base
from app.models.core import vocabulary_check
from app.models.responses import INITIATING_AUTHORITY_CHECK


class ArtifactKind(StrEnum):
    """Closed set of code-owned artifact kinds and their payload schema versions."""

    TIMESERIES = "timeseries:v1"
    RESPONSE_TABLE = "response_table:v1"
    KPI = "kpi:v1"
    MARKDOWN = "markdown:v1"


class ArtifactManifestKind(StrEnum):
    """Closed set of typed artifact input manifests, one per family of evidence."""

    SERIES_SELECTION = "series_selection:v1"
    PREPARED_STUDY = "prepared_study:v1"
    CITATIONS = "citations:v1"


class ArtifactEdgeKind(StrEnum):
    """Closed set of normalized artifact dependency edges."""

    RUN = "run"
    ACQUISITION = "acquisition"
    DATA_SOURCE = "data_source"
    EXPERIMENT = "experiment"
    RESPONSE_RESULT = "response_result"
    MATERIALIZATION = "materialization"


class ArtifactRequestState(StrEnum):
    """Lifecycle of one durable asynchronous materialization request."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


# ``payload_bytes`` is the canonical encoding preparation measured and refuses above.
# PostgreSQL renders jsonb back with a space after every ``:`` and ``,``, which is fewer
# than one extra byte per canonical byte, so twice the canonical ceiling is a backstop a
# payload preparation accepted can never reach and the 413 stays the binding refusal.
ARTIFACT_PAYLOAD_TEXT_BYTES = 2 * ARTIFACT_PAYLOAD_BYTES
# Each edge kind names exactly the identity columns it is defined by; every other
# identity column is required to stay null, so one composite foreign key per kind is the
# only chain that can be satisfied and a dependency read can never return an identity
# this edge's kind does not pin.
_ARTIFACT_EDGE_IDENTITY_COLUMNS = (
    "run_id",
    "acquisition_id",
    "data_source_id",
    "source_sha256",
    "experiment_id",
    "response_id",
    "spec_version_id",
    "analysis_run_id",
    "analysis_result_id",
    "scientific_input_manifest_id",
    "materialization_id",
    "data_revision",
    "context_revision",
    "catalogue_epoch",
    "digest",
)
_ARTIFACT_EDGE_KIND_COLUMNS = {
    "run": (("run_id", "data_revision"), ("catalogue_epoch",)),
    "acquisition": (("run_id", "acquisition_id"), ()),
    "data_source": (("data_source_id", "source_sha256"), ()),
    "experiment": (("experiment_id", "context_revision"), ("catalogue_epoch",)),
    "response_result": (
        (
            "experiment_id",
            "response_id",
            "spec_version_id",
            "analysis_run_id",
            "analysis_result_id",
            "scientific_input_manifest_id",
            "run_id",
            "data_revision",
        ),
        ("catalogue_epoch",),
    ),
    "materialization": (("materialization_id", "digest"), ()),
}


def _artifact_edge_shape() -> str:
    """Render the one-shape-per-kind check the artifact graph migration installs."""
    branches = []
    for kind, (required, permitted) in _ARTIFACT_EDGE_KIND_COLUMNS.items():
        terms = [f"edge_kind = '{kind}'"]
        terms.extend(f"{column} IS NOT NULL" for column in required)
        terms.extend(
            f"{column} IS NULL"
            for column in _ARTIFACT_EDGE_IDENTITY_COLUMNS
            if column not in required and column not in permitted
        )
        branches.append("(" + " AND ".join(terms) + ")")
    return " OR ".join(branches)


_ARTIFACT_EDGE_SHAPE = _artifact_edge_shape()
_ARTIFACT_AUTHORITY = INITIATING_AUTHORITY_CHECK + (
    # An agent acting under a human's delegation attributes the work to that human
    # and carries the delegation's own expiry, with no session and no api key.
    " OR (credential_kind = 'delegated' AND principal_type = 'user' AND session_id IS NULL "
    "AND credential_expires_at IS NOT NULL AND api_key_fingerprint IS NULL)"
)


class Artifact(Base):
    """Workspace-owned saved-evidence identity whose heads name its own version chain.

    A database trigger refuses deletion, freezes identity and attribution, requires
    ``record_revision`` to advance on every update and refuses any change once archived.
    The two head pointers are deferrable composite foreign keys, so one transaction
    creates the artifact, its first version and that version's materialization.

    Attributes:
        id: Artifact identity.
        workspace_id: Workspace owning the artifact.
        kind: Code-owned artifact kind, shared by every version through a composite key.
        title: Current display title, refreshed by publishing a new version.
        state: ``active`` or ``archived``; successful evidence is never deleted.
        record_revision: Precondition counter advanced once per committed change.
        version_count: Number of versions published so far.
        head_version_id: Current definition, which must belong to this artifact.
        head_materialization_id: Current evidence, which must belong to the head version.
        principal_id: Server-derived creating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Creating display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family, when session-authenticated.
        credential_expires_at: Signed access expiry frozen at creation.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        created_at: Creation time.
        archived_at: Archive time, set exactly when the state is archived.
    """

    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_artifacts_id_workspace"),
        UniqueConstraint("id", "workspace_id", "kind", name="uq_artifacts_id_workspace_kind"),
        CheckConstraint(vocabulary_check("kind", ArtifactKind), name="chk_artifacts_kind"),
        CheckConstraint(
            "state IN ('active','archived') AND (state = 'archived') = (archived_at IS NOT NULL)",
            name="chk_artifacts_state",
        ),
        CheckConstraint(
            "record_revision > 0 AND version_count >= 0 "
            "AND (head_version_id IS NULL) = (version_count = 0) "
            "AND (head_materialization_id IS NULL OR head_version_id IS NOT NULL)",
            name="chk_artifacts_counters",
        ),
        CheckConstraint("length(title) BETWEEN 1 AND 200", name="chk_artifacts_title"),
        CheckConstraint("principal_type IN ('user','service')", name="chk_artifacts_principal"),
        CheckConstraint(_ARTIFACT_AUTHORITY, name="chk_artifacts_authority"),
        ForeignKeyConstraint(
            ["head_version_id", "id", "workspace_id"],
            [
                "artifact_versions.id",
                "artifact_versions.artifact_id",
                "artifact_versions.workspace_id",
            ],
            name="artifacts_head_version_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["head_materialization_id", "head_version_id", "id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="artifacts_head_materialization_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index(
            "idx_artifacts_workspace_active",
            "workspace_id",
            "created_at",
            "id",
            postgresql_where=text("state = 'active'"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    state: Mapped[str] = mapped_column(String(10), nullable=False, server_default=text("'active'"))
    record_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("1")
    )
    version_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    head_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    head_materialization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[str] = mapped_column(String(10), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    archived_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class ArtifactVersion(Base):
    """One immutable artifact definition: kind, title, canonical spec and definition hash.

    A database trigger refuses every UPDATE and DELETE. The composite foreign key to
    ``artifacts`` carries the kind, so a version can never describe a different kind
    from the artifact that owns it.

    Attributes:
        id: Version identity.
        artifact_id: Artifact this definition belongs to.
        workspace_id: Shared workspace owner of artifact and version.
        kind: Kind of the owning artifact, enforced relationally.
        version_number: Monotone ordinal within the artifact, from 1.
        title: Title frozen into this definition.
        spec_schema_version: Closed definition schema version.
        spec: Canonical normalized scientific and presentation specification.
        definition_hash: SHA-256 of the canonical definition, computed by the backend.
        principal_id: Server-derived authoring identity.
        principal_type: Human or service identity discriminator.
        actor_name: Authoring display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family, when session-authenticated.
        credential_expires_at: Signed access expiry frozen at authoring.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        created_at: Publication time of this definition.
    """

    __tablename__ = "artifact_versions"
    __table_args__ = (
        UniqueConstraint(
            "id", "artifact_id", "workspace_id", name="uq_artifact_versions_id_parent"
        ),
        UniqueConstraint("id", "workspace_id", name="uq_artifact_versions_id_workspace"),
        UniqueConstraint("artifact_id", "version_number", name="uq_artifact_versions_number"),
        CheckConstraint(
            "version_number > 0 AND spec_schema_version = 1 "
            "AND definition_hash ~ '^[0-9a-f]{64}$' AND length(title) BETWEEN 1 AND 200",
            name="chk_artifact_versions_identity",
        ),
        CheckConstraint(
            "jsonb_typeof(spec) = 'object' "
            f"AND octet_length(spec::text) <= {ARTIFACT_SPEC_BYTES}",
            name="chk_artifact_versions_spec",
        ),
        CheckConstraint(
            "principal_type IN ('user','service')", name="chk_artifact_versions_principal"
        ),
        CheckConstraint(_ARTIFACT_AUTHORITY, name="chk_artifact_versions_authority"),
        ForeignKeyConstraint(
            ["artifact_id", "workspace_id", "kind"],
            ["artifacts.id", "artifacts.workspace_id", "artifacts.kind"],
            name="artifact_versions_artifact_fkey",
            ondelete="RESTRICT",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    artifact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    spec_schema_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    spec: Mapped[Any] = mapped_column(JSONB, nullable=False)
    definition_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[str] = mapped_column(String(10), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ArtifactInputManifest(Base):
    """Immutable frozen input identity of one materialization, with its own edge set.

    This is the honest typed manifest for evidence a scalar manifest cannot describe,
    such as a multi-run reduced series selection. It never replaces or relaxes
    ``ScientificInputManifest``, whose schema covers one scalar execution of one run.
    A database trigger refuses every UPDATE and DELETE.

    Attributes:
        id: Manifest identity.
        workspace_id: Workspace owning every edge in this manifest.
        manifest_kind: Which typed input family the manifest describes.
        schema_version: Closed manifest schema version.
        root_sha256: Canonical digest of the selection and its ordered edges.
        selection: Normalized effective query, with request defaults made explicit.
        catalog_fingerprint: Catalogue content fingerprint consumed, when scientific.
        catalogue_epoch: Catalogue epoch consumed, when scientific.
        edge_count: Exact dependency edge cardinality.
        discovered_series_count: Series discovered before the point budget, for series.
        original_point_count: Eligible observations behind the retained payload.
        retained_point_count: Observations the payload actually carries.
        reduction_algorithm: Display reduction that produced the retained points.
        reduction_version: Version of that reduction.
        created_at: Manifest publication time.
    """

    __tablename__ = "artifact_input_manifests"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_artifact_input_manifests_id_workspace"),
        CheckConstraint(
            vocabulary_check("manifest_kind", ArtifactManifestKind)
            + " AND schema_version = 1 AND root_sha256 ~ '^[0-9a-f]{64}$'",
            name="chk_artifact_input_manifests_identity",
        ),
        CheckConstraint(
            "jsonb_typeof(selection) = 'object' "
            f"AND octet_length(selection::text) <= {ARTIFACT_SPEC_BYTES}",
            name="chk_artifact_input_manifests_selection",
        ),
        CheckConstraint(
            "edge_count BETWEEN 0 AND 4096 "
            "AND (discovered_series_count IS NULL OR discovered_series_count >= 0) "
            "AND (original_point_count IS NULL OR original_point_count >= 0) "
            "AND (retained_point_count IS NULL OR retained_point_count >= 0) "
            "AND (retained_point_count IS NULL OR original_point_count IS NULL "
            "OR retained_point_count <= original_point_count) "
            "AND (reduction_algorithm IS NULL) = (reduction_version IS NULL) "
            "AND (catalog_fingerprint IS NULL OR catalogue_epoch IS NOT NULL) "
            "AND (catalogue_epoch IS NULL OR catalogue_epoch >= 0)",
            name="chk_artifact_input_manifests_counters",
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    manifest_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    schema_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    root_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    selection: Mapped[Any] = mapped_column(JSONB, nullable=False)
    catalog_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    catalogue_epoch: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    edge_count: Mapped[int] = mapped_column(Integer, nullable=False)
    discovered_series_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    original_point_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    retained_point_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reduction_algorithm: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reduction_version: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ArtifactMaterialization(Base):
    """Immutable saved evidence of one artifact version under one frozen input vector.

    The payload is exactly what a renderer receives; nothing fetches current data on
    read. A database trigger refuses every UPDATE and DELETE, so an existing payload,
    hash or pin cannot change when the artifact is versioned, refreshed or archived.
    Semantic deduplication is ``(version_id, dedup_key)``, which covers definition,
    inputs and frozen presentation; it is not the transport idempotency key.

    Attributes:
        id: Materialization identity.
        artifact_id: Artifact owning the version.
        version_id: Definition this evidence was produced from.
        workspace_id: Shared workspace owner of artifact, version and manifest.
        input_manifest_id: Frozen input identity and dependency edges consumed.
        payload: Bounded canonical rendered evidence.
        payload_bytes: Exact canonical byte length of the payload.
        payload_hash: SHA-256 of the canonical payload, computed by the backend.
        presentation_hash: SHA-256 of the frozen presentation the payload was captured under.
        input_vector_hash: SHA-256 of the ordered frozen input identities.
        dedup_key: Definition, input and presentation identity used for semantic reuse.
        warnings: Exact warnings captured with the evidence.
        renderer_profile: Declared render profile the payload targets.
        renderer_build: Build identity of the payload schema that produced it.
        captured_at: When preparation read its scientific snapshot.
        publishing_transaction_id: Server-owned transaction identity, including savepoints.
        created_at: Insertion time inside the command transaction.
    """

    __tablename__ = "artifact_materializations"
    __table_args__ = (
        UniqueConstraint(
            "id", "version_id", "artifact_id", "workspace_id", name="uq_artifact_mat_id_parent"
        ),
        UniqueConstraint("id", "workspace_id", name="uq_artifact_mat_id_workspace"),
        UniqueConstraint("version_id", "dedup_key", name="uq_artifact_mat_dedup"),
        CheckConstraint(
            "payload_hash ~ '^[0-9a-f]{64}$' AND presentation_hash ~ '^[0-9a-f]{64}$' "
            "AND input_vector_hash ~ '^[0-9a-f]{64}$' AND dedup_key ~ '^[0-9a-f]{64}$'",
            name="chk_artifact_mat_digests",
        ),
        CheckConstraint(
            "jsonb_typeof(payload) = 'object' "
            f"AND payload_bytes BETWEEN 1 AND {ARTIFACT_PAYLOAD_BYTES} "
            f"AND octet_length(payload::text) <= {ARTIFACT_PAYLOAD_TEXT_BYTES}",
            name="chk_artifact_mat_payload",
        ),
        CheckConstraint(
            "jsonb_typeof(warnings) = 'array' AND octet_length(warnings::text) <= 65536",
            name="chk_artifact_mat_warnings",
        ),
        ForeignKeyConstraint(
            ["version_id", "artifact_id", "workspace_id"],
            [
                "artifact_versions.id",
                "artifact_versions.artifact_id",
                "artifact_versions.workspace_id",
            ],
            name="artifact_materializations_version_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["input_manifest_id", "workspace_id"],
            ["artifact_input_manifests.id", "artifact_input_manifests.workspace_id"],
            name="artifact_materializations_manifest_fkey",
            ondelete="RESTRICT",
        ),
        Index("idx_artifact_mat_version", "version_id", "created_at", "id"),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    artifact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    input_manifest_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False)
    payload_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    presentation_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    input_vector_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(64), nullable=False)
    warnings: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    renderer_profile: Mapped[str] = mapped_column(String(32), nullable=False)
    renderer_build: Mapped[str] = mapped_column(String(64), nullable=False)
    captured_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    publishing_transaction_id: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("txid_current()")
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ArtifactDependency(Base):
    """One normalized same-workspace dependency edge of an artifact input manifest.

    Each edge kind names exactly the identity columns that define it and leaves the
    rest null, so its one composite foreign key is the only chain that can be
    satisfied: an acquisition edge names its own run, a response-result edge names the
    execution, that execution's own result, that execution's own scalar manifest, and
    the exact spec version of its own response in its own study. Every reference is
    ``ON DELETE RESTRICT``, so pinned evidence cannot be removed while an artifact still
    cites it. Database triggers refuse UPDATE, DELETE and TRUNCATE.

    Attributes:
        manifest_id: Input manifest owning the ordered edge set.
        ordinal: Zero-based position within that manifest.
        workspace_id: Shared workspace owner of the manifest and the referenced row.
        edge_kind: Which identity family this edge names.
        run_id: Consumed run, for run, acquisition and response-result edges.
        acquisition_id: Consumed acquisition of that run.
        data_source_id: Consumed source whose parser and checksum evidence was frozen.
        source_sha256: Verified source digest frozen at capture.
        experiment_id: Study consumed by a prepared response or table.
        response_id: Stable response identity consumed.
        spec_version_id: Immutable response spec version consumed.
        analysis_run_id: Immutable scalar execution consumed.
        analysis_result_id: That execution's single result.
        scientific_input_manifest_id: That execution's own retained input manifest.
        materialization_id: Cited artifact evidence, for narrative citations.
        data_revision: Run scientific revision frozen at capture.
        context_revision: Experiment context revision frozen at capture.
        catalogue_epoch: Catalogue epoch frozen at capture.
        digest: Frozen payload hash of a cited materialization.
    """

    __tablename__ = "artifact_dependencies"
    __table_args__ = (
        CheckConstraint(
            vocabulary_check("edge_kind", ArtifactEdgeKind), name="chk_artifact_dep_kind"
        ),
        CheckConstraint("ordinal BETWEEN 0 AND 4095", name="chk_artifact_dep_ordinal"),
        CheckConstraint(_ARTIFACT_EDGE_SHAPE, name="chk_artifact_dep_shape"),
        CheckConstraint(
            "(source_sha256 IS NULL OR source_sha256 ~ '^[0-9a-f]{64}$') "
            "AND (digest IS NULL OR digest ~ '^[0-9a-f]{64}$') "
            "AND (data_revision IS NULL OR data_revision >= 0) "
            "AND (context_revision IS NULL OR context_revision >= 0) "
            "AND (catalogue_epoch IS NULL OR catalogue_epoch >= 0)",
            name="chk_artifact_dep_evidence",
        ),
        ForeignKeyConstraint(
            ["manifest_id", "workspace_id"],
            ["artifact_input_manifests.id", "artifact_input_manifests.workspace_id"],
            name="artifact_dependencies_manifest_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["run_id", "workspace_id"],
            ["runs.id", "runs.workspace_id"],
            name="artifact_dependencies_run_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["acquisition_id", "workspace_id", "run_id"],
            ["acquisitions.id", "acquisitions.workspace_id", "acquisitions.run_id"],
            name="artifact_dependencies_acquisition_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["data_source_id", "workspace_id"],
            ["data_sources.id", "data_sources.workspace_id"],
            name="artifact_dependencies_data_source_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["experiment_id", "workspace_id"],
            ["experiments.id", "experiments.workspace_id"],
            name="artifact_dependencies_experiment_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["spec_version_id", "response_id", "experiment_id", "workspace_id"],
            [
                "experiment_response_spec_versions.id",
                "experiment_response_spec_versions.response_id",
                "experiment_response_spec_versions.experiment_id",
                "experiment_response_spec_versions.workspace_id",
            ],
            name="artifact_dependencies_spec_version_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "run_id", "workspace_id"],
            ["analysis_runs.id", "analysis_runs.run_id", "analysis_runs.workspace_id"],
            name="artifact_dependencies_analysis_run_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_result_id", "analysis_run_id"],
            ["analysis_results.id", "analysis_results.analysis_run_id"],
            name="artifact_dependencies_analysis_result_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["analysis_run_id", "scientific_input_manifest_id"],
            ["analysis_runs.id", "analysis_runs.input_manifest_id"],
            name="artifact_dependencies_scalar_manifest_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["materialization_id", "workspace_id"],
            ["artifact_materializations.id", "artifact_materializations.workspace_id"],
            name="artifact_dependencies_materialization_fkey",
            ondelete="RESTRICT",
        ),
        Index(
            "idx_artifact_dependencies_data_source",
            "data_source_id",
            postgresql_where=text("data_source_id IS NOT NULL"),
        ),
        Index(
            "uq_artifact_dependencies_identity",
            "manifest_id",
            "edge_kind",
            "run_id",
            "acquisition_id",
            "data_source_id",
            "experiment_id",
            "response_id",
            "analysis_result_id",
            "materialization_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )
    manifest_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    edge_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    acquisition_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    data_source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    source_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    experiment_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    response_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    spec_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    analysis_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    analysis_result_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    scientific_input_manifest_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    materialization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    data_revision: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    context_revision: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    catalogue_epoch: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    digest: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ArtifactMaterializationRequest(Base):
    """Durable typed request for preparation too expensive to complete inside a command.

    The request stores the exact intended definition, the version it may publish to and
    the head it expected, so a completion that arrives after a newer head exists is
    refused rather than installed. A database trigger freezes identity and attribution,
    requires ``control_revision`` to advance, and refuses any change once terminal.
    Success can only name a materialization of exactly ``target_version_id``, which the
    composite foreign key enforces.

    Attributes:
        id: Request identity.
        workspace_id: Workspace of the artifact.
        artifact_id: Artifact whose evidence is being prepared.
        target_version_id: Definition this request may publish evidence for.
        expected_head_materialization_id: Head observed when the request was accepted.
        kind: Artifact kind pinned at admission.
        request_digest: SHA-256 of the canonical intended definition and input vector.
        intent: Frozen normalized definition and bindings the attempt must prepare.
        receipt_id: Command receipt that admitted the request.
        principal_id: Server-derived initiating identity.
        principal_type: Human or service identity discriminator.
        actor_name: Initiating display name.
        credential_kind: Session, API key or registered development authentication.
        session_id: Session family to recheck, when session-authenticated.
        credential_expires_at: Signed expiry; publication rechecks it for a delegation
            and the live family for a session.
        api_key_fingerprint: SHA-256 of the verifier, never the verifier itself.
        state: ``ArtifactRequestState``.
        failure_code: Closed safe reason when failed.
        attempt_count: Attempts claimed so far, at most three.
        materialization_id: Immutable evidence published on success.
        control_revision: Public counter advanced once per state change.
        cancel_requested_at: When cancellation was requested, if ever.
        created_at: Admission time.
        finished_at: Terminal time.
    """

    __tablename__ = "artifact_materialization_requests"
    __table_args__ = (
        UniqueConstraint("id", "workspace_id", name="uq_artifact_requests_id_workspace"),
        CheckConstraint(
            vocabulary_check("state", ArtifactRequestState), name="chk_artifact_requests_state"
        ),
        CheckConstraint(
            "(state IN ('succeeded','failed','cancelled')) = (finished_at IS NOT NULL) "
            "AND (state = 'succeeded') = (materialization_id IS NOT NULL) "
            "AND (state = 'failed') = (failure_code IS NOT NULL) "
            "AND (state <> 'cancelled' OR cancel_requested_at IS NOT NULL) "
            "AND (state <> 'running' OR attempt_count > 0)",
            name="chk_artifact_requests_outcome",
        ),
        CheckConstraint(
            "state <> 'queued' OR cancel_requested_at IS NULL",
            name="chk_artifact_requests_queued_uncancelled",
        ),
        CheckConstraint(
            vocabulary_check("kind", ArtifactKind)
            + " AND request_digest ~ '^[0-9a-f]{64}$'"
            " AND attempt_count BETWEEN 0 AND 3 AND control_revision > 0",
            name="chk_artifact_requests_identity",
        ),
        CheckConstraint(
            "jsonb_typeof(intent) = 'object' "
            f"AND octet_length(intent::text) <= {ARTIFACT_SPEC_BYTES}",
            name="chk_artifact_requests_intent",
        ),
        CheckConstraint(
            "principal_type IN ('user','service')", name="chk_artifact_requests_principal"
        ),
        CheckConstraint(_ARTIFACT_AUTHORITY, name="chk_artifact_requests_authority"),
        ForeignKeyConstraint(
            ["target_version_id", "artifact_id", "workspace_id"],
            [
                "artifact_versions.id",
                "artifact_versions.artifact_id",
                "artifact_versions.workspace_id",
            ],
            name="artifact_requests_version_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["materialization_id", "target_version_id", "artifact_id", "workspace_id"],
            [
                "artifact_materializations.id",
                "artifact_materializations.version_id",
                "artifact_materializations.artifact_id",
                "artifact_materializations.workspace_id",
            ],
            name="artifact_requests_materialization_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["receipt_id", "workspace_id"],
            ["command_receipts.id", "command_receipts.workspace_id"],
            name="artifact_requests_receipt_fkey",
            ondelete="RESTRICT",
            deferrable=True,
            initially="DEFERRED",
        ),
        Index(
            "idx_artifact_requests_queued",
            "created_at",
            postgresql_where=text("state = 'queued'"),
        ),
        Index(
            "uq_artifact_requests_live_version",
            "target_version_id",
            unique=True,
            postgresql_where=text("state IN ('queued','running')"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    artifact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    expected_head_materialization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    intent: Mapped[Any] = mapped_column(JSONB, nullable=False)
    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    principal_type: Mapped[str] = mapped_column(String(10), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    credential_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    credential_expires_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    api_key_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    state: Mapped[str] = mapped_column(String(12), nullable=False, server_default=text("'queued'"))
    failure_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, server_default=text("0")
    )
    materialization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    control_revision: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("1")
    )
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)


class ArtifactMaterializationAttempt(Base):
    """One fenced claim of a materialization request by one supervisor process.

    Identity, token, host identity and the original absolute deadlines are immutable.
    The attempt occupies a workspace preparation slot until ``released_at``, which is
    only allowed once the attempt is finished and its child's exit is proven; clearing
    the registered database backend is not exit evidence.

    Attributes:
        id: Attempt identity.
        workspace_id: Workspace whose slot the attempt occupies.
        request_id: Claimed request.
        admission_id: Shared interactive preparation slot this attempt occupies.
        attempt_number: Claim ordinal within the request, from 1.
        token: Fence token a stale attempt can never match.
        service_instance_id: Supervisor service instance that claimed the request.
        host_boot_id: Kernel boot identity of the claiming host.
        pid_namespace_inode: PID namespace of the claiming service.
        supervisor_pid: Claiming supervisor process.
        supervisor_start_ticks: Kernel start ticks of that supervisor, proving PID identity.
        child_pid: Contained child process, once started.
        child_start_ticks: Kernel start ticks of that child, proving PID identity.
        claimed_at: Claim time.
        sql_deadline_at: Absolute preparation deadline, never renewed.
        wall_deadline_at: Absolute wall deadline, never renewed.
        lease_expires_at: Renewable heartbeat lease expiry.
        heartbeat_at: Last heartbeat.
        cancel_requested_at: When cancellation reached this attempt.
        backend_pid: Registered scientific database backend, while a snapshot is open.
        backend_start: Start time of that backend.
        backend_application_name: Application name that backend carries.
        finished_at: When the attempt stopped doing work.
        terminal_reason: Closed reason the attempt ended.
        exit_confirmed_at: When the child's exit was verified through its pidfd.
        released_at: When the slot was released.
    """

    __tablename__ = "artifact_materialization_attempts"
    __table_args__ = (
        UniqueConstraint("token", name="uq_artifact_attempts_token"),
        UniqueConstraint("admission_id", name="uq_artifact_attempts_admission"),
        UniqueConstraint("request_id", "attempt_number", name="uq_artifact_attempts_number"),
        CheckConstraint("attempt_number BETWEEN 1 AND 3", name="chk_artifact_attempts_number"),
        CheckConstraint(
            "claimed_at < sql_deadline_at AND sql_deadline_at <= wall_deadline_at "
            "AND lease_expires_at > claimed_at AND heartbeat_at >= claimed_at",
            name="chk_artifact_attempts_deadlines",
        ),
        CheckConstraint(
            "(child_pid IS NULL) = (child_start_ticks IS NULL) "
            "AND (child_pid IS NULL OR child_pid > 0) AND supervisor_pid > 0 "
            "AND supervisor_start_ticks >= 0 AND pid_namespace_inode > 0 "
            "AND (backend_pid IS NULL) = (backend_start IS NULL) "
            "AND (backend_pid IS NULL) = (backend_application_name IS NULL)",
            name="chk_artifact_attempts_process",
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (terminal_reason IS NULL) "
            "AND (exit_confirmed_at IS NULL OR finished_at IS NOT NULL) "
            "AND (released_at IS NULL OR (finished_at IS NOT NULL "
            "AND exit_confirmed_at IS NOT NULL AND backend_pid IS NULL))",
            name="chk_artifact_attempts_terminal",
        ),
        ForeignKeyConstraint(
            ["request_id", "workspace_id"],
            [
                "artifact_materialization_requests.id",
                "artifact_materialization_requests.workspace_id",
            ],
            name="artifact_attempts_request_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["admission_id"],
            ["scientific_preparation_admissions.id"],
            name="artifact_attempts_admission_fkey",
            ondelete="RESTRICT",
        ),
        Index(
            "idx_artifact_attempts_occupancy",
            "workspace_id",
            postgresql_where=text("released_at IS NULL"),
        ),
        Index(
            "uq_artifact_attempts_unreleased",
            "request_id",
            unique=True,
            postgresql_where=text("released_at IS NULL"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()")
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="RESTRICT"), nullable=False
    )
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    admission_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    attempt_number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    service_instance_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    host_boot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    pid_namespace_inode: Mapped[int] = mapped_column(BigInteger, nullable=False)
    supervisor_pid: Mapped[int] = mapped_column(Integer, nullable=False)
    supervisor_start_ticks: Mapped[int] = mapped_column(BigInteger, nullable=False)
    child_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    child_start_ticks: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    claimed_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    sql_deadline_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    wall_deadline_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    backend_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    backend_start: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    backend_application_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    terminal_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    exit_confirmed_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True
    )
    released_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
