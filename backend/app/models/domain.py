"""SQLAlchemy models defining the FermPlot database schema for bioprocess time-series data."""

from enum import StrEnum as StrEnum
from fractions import Fraction as Fraction

from sqlalchemy import (
    BigInteger as BigInteger,
    Boolean as Boolean,
    CheckConstraint as CheckConstraint,
    Column as Column,
    Computed as Computed,
    Float as Float,
    ForeignKey as ForeignKey,
    ForeignKeyConstraint as ForeignKeyConstraint,
    Index as Index,
    Integer as Integer,
    LargeBinary as LargeBinary,
    Numeric as Numeric,
    SmallInteger as SmallInteger,
    String as String,
    Text as Text,
    UniqueConstraint as UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import (
    ARRAY as ARRAY,
    JSONB as JSONB,
    TIMESTAMP as TIMESTAMP,
    UUID as UUID,
)
from sqlalchemy.orm import relationship as relationship, validates as validates
from sqlalchemy.sql import text as text

from app.models.base import Base as Base
from app.core.exact_ratio import (
    ratio_from_columns as ratio_from_columns,
    ratio_to_columns as ratio_to_columns,
)
from app.core.quality import (
    validate_quality_value as validate_quality_value,
    validate_validation_flags as validate_validation_flags,
)
from app.models.metrics import (
    MeasurementType as MeasurementType,
    MetricHierarchy as MetricHierarchy,
    MetricRevision as MetricRevision,
)
from app.models.clock_alignment import SourceClockAlignment as SourceClockAlignment
from app.models.core import (
    no_infinity_check as no_infinity_check,
    vocabulary_check as vocabulary_check,
    AuditAction as AuditAction,
    TargetType as TargetType,
    UnitResolutionState as UnitResolutionState,
    ValueCondition as ValueCondition,
    UNIT_RESOLUTION_STATES as UNIT_RESOLUTION_STATES,
    MAPPING_UNIT_RESOLUTION_STATES as MAPPING_UNIT_RESOLUTION_STATES,
    mapping_unit_state_fits as mapping_unit_state_fits,
    unit_resolution_check as unit_resolution_check,
    ScientificCatalogEpoch as ScientificCatalogEpoch,
    ScientificRateUnit as ScientificRateUnit,
    Unit as Unit,
    UnitAlias as UnitAlias,
    Workspace as Workspace,
    User as User,
    Role as Role,
    ROLE_NAMES as ROLE_NAMES,
    UserRole as UserRole,
    ServicePrincipal as ServicePrincipal,
    ServicePrincipalRole as ServicePrincipalRole,
    WorkspaceMembership as WorkspaceMembership,
    AccessRequest as AccessRequest,
    SessionRevocationReason as SessionRevocationReason,
    UserSession as UserSession,
    UploadedFile as UploadedFile,
    Measurement as Measurement,
    CurationAction as CurationAction,
    RunMetric as RunMetric,
    AuditLog as AuditLog,
    AuditIdempotencyKey as AuditIdempotencyKey,
    RunEvent as RunEvent,
    ProcessPhase as ProcessPhase,
    DataSourceKind as DataSourceKind,
    DataSourceOriginProvenance as DataSourceOriginProvenance,
    DataSource as DataSource,
    Acquisition as Acquisition,
    AcquisitionSourceSegment as AcquisitionSourceSegment,
    IngestionJob as IngestionJob,
    MetricMapping as MetricMapping,
    MeasurementRaw as MeasurementRaw,
    MeasurementNormalized as MeasurementNormalized,
    Sample as Sample,
    SampleImport as SampleImport,
    AssayResult as AssayResult,
)
from app.models.corpus import (
    CorpusLoad as CorpusLoad,
    CorpusLoadItem as CorpusLoadItem,
)
from app.models.channels import (
    CHANNEL_QUALITY_CODES as CHANNEL_QUALITY_CODES,
    CHANNEL_VALUE_CONDITION_CODES as CHANNEL_VALUE_CONDITION_CODES,
    MeasurementChannel as MeasurementChannel,
    MeasurementPointOverride as MeasurementPointOverride,
)
from app.models.curation_replay import (
    CurationReplayOutcome as CurationReplayOutcome,
    OrphanReason as OrphanReason,
    ReplayOutcome as ReplayOutcome,
)
from app.models.analysis import (
    AnalysisResult as AnalysisResult,
    AnalysisRun as AnalysisRun,
    AnalysisRunStatus as AnalysisRunStatus,
)
from app.models.delegation import (
    DelegatedResourceMode as DelegatedResourceMode,
    DelegatedScope as DelegatedScope,
    DELEGATED_FIXED_RUN_MIN as DELEGATED_FIXED_RUN_MIN,
    DELEGATED_FIXED_RUN_MAX as DELEGATED_FIXED_RUN_MAX,
    CredentialRevocationReason as CredentialRevocationReason,
    DelegatedCredential as DelegatedCredential,
    DelegatedCredentialScope as DelegatedCredentialScope,
    DelegatedCredentialRun as DelegatedCredentialRun,
    DelegatedCredentialUsage as DelegatedCredentialUsage,
)
from app.models.command_receipts import (
    CommandReceipt as CommandReceipt,
    CommandReceiptExperiment as CommandReceiptExperiment,
)
from app.models.experiments import (
    experiment_editable as experiment_editable,
    ExperimentType as ExperimentType,
    Experiment as Experiment,
    SampleRole as SampleRole,
    DesignRole as DesignRole,
    ReplicateKind as ReplicateKind,
    FactorKind as FactorKind,
    ConditionKind as ConditionKind,
    ExperimentReferenceRun as ExperimentReferenceRun,
    ExperimentCompletionSnapshot as ExperimentCompletionSnapshot,
    ExperimentCompletionScalarPin as ExperimentCompletionScalarPin,
    ExperimentChange as ExperimentChange,
    ExperimentDesignUnit as ExperimentDesignUnit,
    ExperimentUnitBinding as ExperimentUnitBinding,
    FactorDefinition as FactorDefinition,
    FactorDefinitionVersion as FactorDefinitionVersion,
    ConditionAssignment as ConditionAssignment,
)
from app.models.organisms import Organism as Organism
from app.models.species import (
    Species as Species,
    SpeciesPart as SpeciesPart,
    SpeciesRevision as SpeciesRevision,
)
from app.models.runs import (
    RunOriginKind as RunOriginKind,
    Run as Run,
)
from app.models.responses import (
    INITIATING_AUTHORITY_CHECK as INITIATING_AUTHORITY_CHECK,
    PilotCatalogueRegistration as PilotCatalogueRegistration,
    ActivePilotCataloguePlan as ActivePilotCataloguePlan,
    ExperimentResponseDefinition as ExperimentResponseDefinition,
    ExperimentResponseSpecVersion as ExperimentResponseSpecVersion,
    ScientificWorkspaceControl as ScientificWorkspaceControl,
    ResponseJobBatch as ResponseJobBatch,
    PreviewJob as PreviewJob,
    ResponseJob as ResponseJob,
    ExperimentResponseResult as ExperimentResponseResult,
)
from app.models.retained import (
    RetainedStorageCapacity as RetainedStorageCapacity,
    ScientificStorageBudget as ScientificStorageBudget,
    ScientificStorageReservation as ScientificStorageReservation,
    UploadCleanupFailure as UploadCleanupFailure,
    IngestionUploadDestination as IngestionUploadDestination,
    ScientificBlob as ScientificBlob,
    ScientificInputManifest as ScientificInputManifest,
    ScientificManifestChunk as ScientificManifestChunk,
    ScientificManifestSource as ScientificManifestSource,
)
from app.models.staged_sources import (
    StagedSourceFile as StagedSourceFile,
    StagedSourceFileLayout as StagedSourceFileLayout,
)
from app.models.source_profiles import (
    ChannelIgnoreReason as ChannelIgnoreReason,
    SourceProfileRevisionState as SourceProfileRevisionState,
    SourceProfile as SourceProfile,
    SourceProfileRevision as SourceProfileRevision,
)
from app.models.source_file_splits import SourceFileSplitSeries as SourceFileSplitSeries
from app.models.source_file_batches import (
    BatchFileOutcome as BatchFileOutcome,
    BatchFilePlace as BatchFilePlace,
    SourceFileBatchFile as SourceFileBatchFile,
)
from app.models.jobs import Job as Job
from app.models.preparation import (
    ScientificPreparationAdmission as ScientificPreparationAdmission,
)
from app.models.artifacts import (
    ArtifactKind as ArtifactKind,
    ArtifactManifestKind as ArtifactManifestKind,
    ArtifactEdgeKind as ArtifactEdgeKind,
    ARTIFACT_PAYLOAD_BYTES as ARTIFACT_PAYLOAD_BYTES,
    ARTIFACT_PAYLOAD_TEXT_BYTES as ARTIFACT_PAYLOAD_TEXT_BYTES,
    ARTIFACT_SPEC_BYTES as ARTIFACT_SPEC_BYTES,
    _ARTIFACT_EDGE_IDENTITY_COLUMNS as _ARTIFACT_EDGE_IDENTITY_COLUMNS,
    _ARTIFACT_EDGE_KIND_COLUMNS as _ARTIFACT_EDGE_KIND_COLUMNS,
    _artifact_edge_shape as _artifact_edge_shape,
    _ARTIFACT_EDGE_SHAPE as _ARTIFACT_EDGE_SHAPE,
    _ARTIFACT_AUTHORITY as _ARTIFACT_AUTHORITY,
    Artifact as Artifact,
    ArtifactVersion as ArtifactVersion,
    ArtifactInputManifest as ArtifactInputManifest,
    ArtifactMaterialization as ArtifactMaterialization,
    ArtifactDependency as ArtifactDependency,
    ArtifactMaterializationRequest as ArtifactMaterializationRequest,
)
from app.models.boards import (
    BoardMode as BoardMode,
    BoardItemBinding as BoardItemBinding,
    BoardItemOrigin as BoardItemOrigin,
    BOARD_LAYOUT_BYTES as BOARD_LAYOUT_BYTES,
    BOARD_BINDINGS_BYTES as BOARD_BINDINGS_BYTES,
    _BOARD_TEMPLATE_PROVENANCE as _BOARD_TEMPLATE_PROVENANCE,
    Board as Board,
    BoardItem as BoardItem,
    BoardCitation as BoardCitation,
)
from app.models.reports import (
    REPORT_ITEM_LIMIT as REPORT_ITEM_LIMIT,
    REPORT_CHART_PANEL_LIMIT as REPORT_CHART_PANEL_LIMIT,
    REPORT_RETAINED_POINT_LIMIT as REPORT_RETAINED_POINT_LIMIT,
    REPORT_MANIFEST_BYTES as REPORT_MANIFEST_BYTES,
    REPORT_LAYOUT_BYTES as REPORT_LAYOUT_BYTES,
    REPORT_RENDERER_PROFILE as REPORT_RENDERER_PROFILE,
    _REPORT_PUBLISHER as _REPORT_PUBLISHER,
    ReportPublication as ReportPublication,
    ReportPublicationItem as ReportPublicationItem,
    ReportPublicationCitation as ReportPublicationCitation,
)
