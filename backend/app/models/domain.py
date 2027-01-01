"""SQLAlchemy models defining the FermPlot database schema for bioprocess time-series data."""

from enum import StrEnum as StrEnum
from fractions import Fraction as Fraction

from sqlalchemy import (
    BigInteger as BigInteger,
)
from sqlalchemy import (
    Boolean as Boolean,
)
from sqlalchemy import (
    CheckConstraint as CheckConstraint,
)
from sqlalchemy import (
    Column as Column,
)
from sqlalchemy import (
    Computed as Computed,
)
from sqlalchemy import (
    Float as Float,
)
from sqlalchemy import (
    ForeignKey as ForeignKey,
)
from sqlalchemy import (
    ForeignKeyConstraint as ForeignKeyConstraint,
)
from sqlalchemy import (
    Index as Index,
)
from sqlalchemy import (
    Integer as Integer,
)
from sqlalchemy import (
    LargeBinary as LargeBinary,
)
from sqlalchemy import (
    Numeric as Numeric,
)
from sqlalchemy import (
    SmallInteger as SmallInteger,
)
from sqlalchemy import (
    String as String,
)
from sqlalchemy import (
    Text as Text,
)
from sqlalchemy import (
    UniqueConstraint as UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import (
    ARRAY as ARRAY,
)
from sqlalchemy.dialects.postgresql import (
    JSONB as JSONB,
)
from sqlalchemy.dialects.postgresql import (
    TIMESTAMP as TIMESTAMP,
)
from sqlalchemy.dialects.postgresql import (
    UUID as UUID,
)
from sqlalchemy.orm import relationship as relationship
from sqlalchemy.orm import validates as validates
from sqlalchemy.sql import text as text

from app.core.exact_ratio import (
    ratio_from_columns as ratio_from_columns,
)
from app.core.exact_ratio import (
    ratio_to_columns as ratio_to_columns,
)
from app.core.quality import (
    validate_quality_value as validate_quality_value,
)
from app.core.quality import (
    validate_validation_flags as validate_validation_flags,
)
from app.models.analysis import (
    AnalysisResult as AnalysisResult,
)
from app.models.analysis import (
    AnalysisRun as AnalysisRun,
)
from app.models.analysis import (
    AnalysisRunStatus as AnalysisRunStatus,
)
from app.models.artifacts import (
    _ARTIFACT_AUTHORITY as _ARTIFACT_AUTHORITY,
)
from app.models.artifacts import (
    _ARTIFACT_EDGE_IDENTITY_COLUMNS as _ARTIFACT_EDGE_IDENTITY_COLUMNS,
)
from app.models.artifacts import (
    _ARTIFACT_EDGE_KIND_COLUMNS as _ARTIFACT_EDGE_KIND_COLUMNS,
)
from app.models.artifacts import (
    _ARTIFACT_EDGE_SHAPE as _ARTIFACT_EDGE_SHAPE,
)
from app.models.artifacts import (
    ARTIFACT_PAYLOAD_BYTES as ARTIFACT_PAYLOAD_BYTES,
)
from app.models.artifacts import (
    ARTIFACT_PAYLOAD_TEXT_BYTES as ARTIFACT_PAYLOAD_TEXT_BYTES,
)
from app.models.artifacts import (
    ARTIFACT_SPEC_BYTES as ARTIFACT_SPEC_BYTES,
)
from app.models.artifacts import (
    Artifact as Artifact,
)
from app.models.artifacts import (
    ArtifactDependency as ArtifactDependency,
)
from app.models.artifacts import (
    ArtifactEdgeKind as ArtifactEdgeKind,
)
from app.models.artifacts import (
    ArtifactInputManifest as ArtifactInputManifest,
)
from app.models.artifacts import (
    ArtifactKind as ArtifactKind,
)
from app.models.artifacts import (
    ArtifactManifestKind as ArtifactManifestKind,
)
from app.models.artifacts import (
    ArtifactMaterialization as ArtifactMaterialization,
)
from app.models.artifacts import (
    ArtifactMaterializationRequest as ArtifactMaterializationRequest,
)
from app.models.artifacts import (
    ArtifactVersion as ArtifactVersion,
)
from app.models.artifacts import (
    _artifact_edge_shape as _artifact_edge_shape,
)
from app.models.audit_vocabulary import (
    CHANGE_REASON_NOTE_MAX_LENGTH as CHANGE_REASON_NOTE_MAX_LENGTH,
)
from app.models.audit_vocabulary import (
    AuditAction as AuditAction,
)
from app.models.audit_vocabulary import (
    ChangeReason as ChangeReason,
)
from app.models.audit_vocabulary import (
    TargetType as TargetType,
)
from app.models.base import Base as Base
from app.models.boards import (
    _BOARD_TEMPLATE_PROVENANCE as _BOARD_TEMPLATE_PROVENANCE,
)
from app.models.boards import (
    BOARD_BINDINGS_BYTES as BOARD_BINDINGS_BYTES,
)
from app.models.boards import (
    BOARD_LAYOUT_BYTES as BOARD_LAYOUT_BYTES,
)
from app.models.boards import (
    Board as Board,
)
from app.models.boards import (
    BoardCitation as BoardCitation,
)
from app.models.boards import (
    BoardItem as BoardItem,
)
from app.models.boards import (
    BoardItemBinding as BoardItemBinding,
)
from app.models.boards import (
    BoardItemOrigin as BoardItemOrigin,
)
from app.models.channels import (
    CHANNEL_QUALITY_CODES as CHANNEL_QUALITY_CODES,
)
from app.models.channels import (
    CHANNEL_VALUE_CONDITION_CODES as CHANNEL_VALUE_CONDITION_CODES,
)
from app.models.channels import (
    MeasurementChannel as MeasurementChannel,
)
from app.models.channels import (
    MeasurementPointOverride as MeasurementPointOverride,
)
from app.models.channels import (
    RemovedSourceRow as RemovedSourceRow,
)
from app.models.clock_alignment import SourceClockAlignment as SourceClockAlignment
from app.models.command_receipts import (
    CommandReceipt as CommandReceipt,
)
from app.models.command_receipts import (
    CommandReceiptExperiment as CommandReceiptExperiment,
)
from app.models.core import (
    MAPPING_UNIT_RESOLUTION_STATES as MAPPING_UNIT_RESOLUTION_STATES,
)
from app.models.core import (
    ROLE_NAMES as ROLE_NAMES,
)
from app.models.core import (
    UNIT_RESOLUTION_STATES as UNIT_RESOLUTION_STATES,
)
from app.models.core import (
    AccessRequest as AccessRequest,
)
from app.models.core import (
    Acquisition as Acquisition,
)
from app.models.core import (
    AcquisitionSourceSegment as AcquisitionSourceSegment,
)
from app.models.core import (
    AssayResult as AssayResult,
)
from app.models.core import (
    AuditIdempotencyKey as AuditIdempotencyKey,
)
from app.models.core import (
    AuditLog as AuditLog,
)
from app.models.core import (
    CurationAction as CurationAction,
)
from app.models.core import (
    DataSource as DataSource,
)
from app.models.core import (
    DataSourceKind as DataSourceKind,
)
from app.models.core import (
    DataSourceOriginProvenance as DataSourceOriginProvenance,
)
from app.models.core import (
    IngestionJob as IngestionJob,
)
from app.models.core import (
    MetricMapping as MetricMapping,
)
from app.models.core import (
    ProcessPhase as ProcessPhase,
)
from app.models.core import (
    Role as Role,
)
from app.models.core import (
    Sample as Sample,
)
from app.models.core import (
    ScientificCatalogEpoch as ScientificCatalogEpoch,
)
from app.models.core import (
    ScientificRateUnit as ScientificRateUnit,
)
from app.models.core import (
    ServicePrincipal as ServicePrincipal,
)
from app.models.core import (
    ServicePrincipalRole as ServicePrincipalRole,
)
from app.models.core import (
    SessionRevocationReason as SessionRevocationReason,
)
from app.models.core import (
    Unit as Unit,
)
from app.models.core import (
    UnitAlias as UnitAlias,
)
from app.models.core import (
    UnitResolutionState as UnitResolutionState,
)
from app.models.core import (
    UploadedFile as UploadedFile,
)
from app.models.core import (
    User as User,
)
from app.models.core import (
    UserRole as UserRole,
)
from app.models.core import (
    UserSession as UserSession,
)
from app.models.core import (
    ValueCondition as ValueCondition,
)
from app.models.core import (
    Workspace as Workspace,
)
from app.models.core import (
    WorkspaceMembership as WorkspaceMembership,
)
from app.models.core import (
    mapping_unit_state_fits as mapping_unit_state_fits,
)
from app.models.core import (
    unit_resolution_check as unit_resolution_check,
)
from app.models.core import (
    vocabulary_check as vocabulary_check,
)
from app.models.corpus import (
    CorpusLoad as CorpusLoad,
)
from app.models.corpus import (
    CorpusLoadItem as CorpusLoadItem,
)
from app.models.curation_replay import (
    CurationReplayOutcome as CurationReplayOutcome,
)
from app.models.curation_replay import (
    OrphanReason as OrphanReason,
)
from app.models.curation_replay import (
    ReplayOutcome as ReplayOutcome,
)
from app.models.delegation import (
    DELEGATED_FIXED_RUN_MAX as DELEGATED_FIXED_RUN_MAX,
)
from app.models.delegation import (
    DELEGATED_FIXED_RUN_MIN as DELEGATED_FIXED_RUN_MIN,
)
from app.models.delegation import (
    CredentialRevocationReason as CredentialRevocationReason,
)
from app.models.delegation import (
    DelegatedCredential as DelegatedCredential,
)
from app.models.delegation import (
    DelegatedCredentialRun as DelegatedCredentialRun,
)
from app.models.delegation import (
    DelegatedCredentialScope as DelegatedCredentialScope,
)
from app.models.delegation import (
    DelegatedCredentialUsage as DelegatedCredentialUsage,
)
from app.models.delegation import (
    DelegatedResourceMode as DelegatedResourceMode,
)
from app.models.delegation import (
    DelegatedScope as DelegatedScope,
)
from app.models.experiment_conditions import (
    ConditionAssignment as ConditionAssignment,
)
from app.models.experiment_conditions import (
    ConditionKind as ConditionKind,
)
from app.models.experiments import (
    DesignRole as DesignRole,
)
from app.models.experiments import (
    Experiment as Experiment,
)
from app.models.experiments import (
    ExperimentChange as ExperimentChange,
)
from app.models.experiments import (
    ExperimentCompletionScalarPin as ExperimentCompletionScalarPin,
)
from app.models.experiments import (
    ExperimentCompletionSnapshot as ExperimentCompletionSnapshot,
)
from app.models.experiments import (
    ExperimentDesignUnit as ExperimentDesignUnit,
)
from app.models.experiments import (
    ExperimentReferenceRun as ExperimentReferenceRun,
)
from app.models.experiments import (
    ExperimentType as ExperimentType,
)
from app.models.experiments import (
    ExperimentUnitBinding as ExperimentUnitBinding,
)
from app.models.experiments import (
    FactorDefinition as FactorDefinition,
)
from app.models.experiments import (
    FactorDefinitionVersion as FactorDefinitionVersion,
)
from app.models.experiments import (
    FactorKind as FactorKind,
)
from app.models.experiments import (
    ReplicateKind as ReplicateKind,
)
from app.models.experiments import (
    SampleRole as SampleRole,
)
from app.models.experiments import (
    experiment_editable as experiment_editable,
)
from app.models.jobs import Job as Job
from app.models.metrics import (
    MeasurementType as MeasurementType,
)
from app.models.metrics import (
    MetricHierarchy as MetricHierarchy,
)
from app.models.metrics import (
    MetricRevision as MetricRevision,
)
from app.models.notes import Note as Note
from app.models.oidc import OidcAttempt as OidcAttempt
from app.models.oidc import OidcIdentity as OidcIdentity
from app.models.organisms import Organism as Organism
from app.models.preparation import (
    ScientificPreparationAdmission as ScientificPreparationAdmission,
)
from app.models.reference_sets import ReferenceMember as ReferenceMember
from app.models.reference_sets import ReferenceSet as ReferenceSet
from app.models.reports import (
    _REPORT_PUBLISHER as _REPORT_PUBLISHER,
)
from app.models.reports import (
    REPORT_ITEM_LIMIT as REPORT_ITEM_LIMIT,
)
from app.models.reports import (
    REPORT_LAYOUT_BYTES as REPORT_LAYOUT_BYTES,
)
from app.models.reports import (
    REPORT_MANIFEST_BYTES as REPORT_MANIFEST_BYTES,
)
from app.models.reports import (
    REPORT_RENDERER_PROFILE as REPORT_RENDERER_PROFILE,
)
from app.models.reports import (
    REPORT_RETAINED_POINT_LIMIT as REPORT_RETAINED_POINT_LIMIT,
)
from app.models.reports import (
    ReportPublication as ReportPublication,
)
from app.models.reports import (
    ReportPublicationCitation as ReportPublicationCitation,
)
from app.models.reports import (
    ReportPublicationItem as ReportPublicationItem,
)
from app.models.response_definitions import (
    ExperimentResponseDefinition as ExperimentResponseDefinition,
)
from app.models.response_spec_metrics import (
    ExperimentResponseSpecMetric as ExperimentResponseSpecMetric,
)
from app.models.responses import (
    INITIATING_AUTHORITY_CHECK as INITIATING_AUTHORITY_CHECK,
)
from app.models.responses import (
    ActivePilotCataloguePlan as ActivePilotCataloguePlan,
)
from app.models.responses import (
    ExperimentResponseResult as ExperimentResponseResult,
)
from app.models.responses import (
    ExperimentResponseSpecVersion as ExperimentResponseSpecVersion,
)
from app.models.responses import (
    ExperimentResponseValueChange as ExperimentResponseValueChange,
)
from app.models.responses import (
    PilotCatalogueRegistration as PilotCatalogueRegistration,
)
from app.models.responses import (
    PreviewJob as PreviewJob,
)
from app.models.responses import (
    ResponseJob as ResponseJob,
)
from app.models.responses import (
    ResponseJobBatch as ResponseJobBatch,
)
from app.models.responses import (
    ScientificWorkspaceControl as ScientificWorkspaceControl,
)
from app.models.responses import (
    SystemRecomputeState as SystemRecomputeState,
)
from app.models.retained import (
    IngestionUploadDestination as IngestionUploadDestination,
)
from app.models.retained import (
    RetainedStorageCapacity as RetainedStorageCapacity,
)
from app.models.retained import (
    ScientificBlob as ScientificBlob,
)
from app.models.retained import (
    ScientificInputManifest as ScientificInputManifest,
)
from app.models.retained import (
    ScientificManifestChunk as ScientificManifestChunk,
)
from app.models.retained import (
    ScientificManifestSource as ScientificManifestSource,
)
from app.models.retained import (
    ScientificStorageBudget as ScientificStorageBudget,
)
from app.models.retained import (
    ScientificStorageReservation as ScientificStorageReservation,
)
from app.models.retained import (
    UploadCleanupFailure as UploadCleanupFailure,
)
from app.models.retained_balance import (
    ScientificManifestAcquisition as ScientificManifestAcquisition,
)
from app.models.run_calibrations import RunCalibration as RunCalibration
from app.models.run_events import EventKind as EventKind
from app.models.run_events import OperationMode as OperationMode
from app.models.run_events import RunEvent as RunEvent
from app.models.run_gas import RunGasSource as RunGasSource
from app.models.run_opening_amounts import RunOpeningAmount as RunOpeningAmount
from app.models.run_quantities import RunQuantity as RunQuantity
from app.models.run_solutions import RunSolution as RunSolution
from app.models.run_solutions import RunSolutionAddition as RunSolutionAddition
from app.models.run_solutions import RunSolutionLine as RunSolutionLine
from app.models.run_volumes import RunVolumeSource as RunVolumeSource
from app.models.runs import (
    Run as Run,
)
from app.models.runs import (
    RunOriginKind as RunOriginKind,
)
from app.models.runs import RunTemplate as RunTemplate
from app.models.runs import (
    SeedLink as SeedLink,
)
from app.models.sample_imports import (
    SampleImport as SampleImport,
)
from app.models.source_file_batches import (
    BatchFileOutcome as BatchFileOutcome,
)
from app.models.source_file_batches import (
    BatchFilePlace as BatchFilePlace,
)
from app.models.source_file_batches import (
    SourceFileBatchFile as SourceFileBatchFile,
)
from app.models.source_file_splits import SourceFileSplitSeries as SourceFileSplitSeries
from app.models.source_profile_scan import SourceProfileScanProgress as SourceProfileScanProgress
from app.models.source_profiles import (
    ChannelIgnoreReason as ChannelIgnoreReason,
)
from app.models.source_profiles import (
    SourceProfile as SourceProfile,
)
from app.models.source_profiles import (
    SourceProfileRevision as SourceProfileRevision,
)
from app.models.source_profiles import (
    SourceProfileRevisionState as SourceProfileRevisionState,
)
from app.models.species import (
    Species as Species,
)
from app.models.species import (
    SpeciesPart as SpeciesPart,
)
from app.models.species import (
    SpeciesRevision as SpeciesRevision,
)
from app.models.staged_sources import SourcePreviewJob as SourcePreviewJob
from app.models.staged_sources import (
    StagedSourceFile as StagedSourceFile,
)
from app.models.staged_sources import (
    StagedSourceFileLayout as StagedSourceFileLayout,
)
from app.models.vessels import Vessel as Vessel
