# Vulture parses these references without importing this file.

ArtifactKind.RESPONSE_TABLE  # vocabulary_check iterates ArtifactKind for artifact kind CHECKs.
ArtifactKind.KPI  # vocabulary_check iterates ArtifactKind for artifact kind CHECKs.
ArtifactKind.MARKDOWN  # vocabulary_check iterates ArtifactKind for artifact kind CHECKs.
BoardMode.GRID  # vocabulary_check iterates BoardMode for chk_boards_mode.
BoardMode.DOCUMENT  # vocabulary_check iterates BoardMode for chk_boards_mode.
BoardItemBinding.CURRENT  # vocabulary_check iterates BoardItemBinding for chk_board_items_binding.
BoardItemBinding.PINNED  # vocabulary_check iterates BoardItemBinding for chk_board_items_binding.
BoardItemOrigin.MANUAL  # vocabulary_check iterates BoardItemOrigin for chk_board_items_origin.
BoardItemOrigin.TEMPLATE  # vocabulary_check iterates BoardItemOrigin for chk_board_items_origin.
BoardItemOrigin.DETACHED  # vocabulary_check iterates BoardItemOrigin for chk_board_items_origin.
ValueCondition.INVALID_LEXICAL  # vocabulary_check iterates ValueCondition for observation CHECKs.
SessionRevocationReason.UNRECORDED  # vocabulary_check supplies chk_user_sessions_revoked_reason.
DelegatedResourceMode.WORKSPACE  # vocabulary_check supplies the delegated-resource mode CHECK.
DelegatedScope.DATA_READ  # vocabulary_check iterates DelegatedScope for the scope CHECK.
DelegatedScope.EXPERIMENTS_READ  # vocabulary_check iterates DelegatedScope for the scope CHECK.
DelegatedScope.EXPERIMENTS_DRAFT  # vocabulary_check iterates DelegatedScope for the scope CHECK.
DelegatedScope.ARTIFACTS_READ  # vocabulary_check iterates DelegatedScope for the scope CHECK.
DelegatedScope.ARTIFACTS_DRAFT  # vocabulary_check iterates DelegatedScope for the scope CHECK.
DelegatedScope.TEMPLATES_READ  # vocabulary_check iterates DelegatedScope for the scope CHECK.
CredentialRevocationReason.WORKSPACE_QUARANTINED  # vocabulary_check supplies the revocation CHECK.
ExperimentType.PROCESS_DEVELOPMENT  # vocabulary_check supplies chk_experiments_experiment_type.
ExperimentType.OPTIMIZATION  # vocabulary_check supplies chk_experiments_experiment_type.
ExperimentType.CHARACTERIZATION  # vocabulary_check supplies chk_experiments_experiment_type.
ExperimentType.COMPARISON  # vocabulary_check supplies chk_experiments_experiment_type.
ExperimentType.OTHER  # vocabulary_check supplies chk_experiments_experiment_type.
ExperimentType.UNKNOWN  # vocabulary_check supplies chk_experiments_experiment_type.
SampleRole.TREATMENT  # vocabulary_check supplies chk_experiment_design_units_sample_role.
SampleRole.CONTROL  # vocabulary_check supplies chk_experiment_design_units_sample_role.
DesignRole.FACTORIAL  # vocabulary_check supplies chk_experiment_design_units_design_role.
DesignRole.CENTER_POINT  # vocabulary_check supplies chk_experiment_design_units_design_role.
DesignRole.VALIDATION  # vocabulary_check supplies chk_experiment_design_units_design_role.
ReplicateKind.INDEPENDENT  # vocabulary_check supplies chk_experiment_design_units_replicate_kind.
ReplicateKind.GROUPED  # vocabulary_check supplies chk_experiment_design_units_replicate_kind.
FactorKind.NUMERIC  # vocabulary_check iterates FactorKind for factor kind CHECKs.
FactorKind.CATEGORICAL  # vocabulary_check iterates FactorKind for factor kind CHECKs.
ConditionKind.RECORDED  # vocabulary_check supplies chk_condition_assignments_kind.

Unit.derived_units  # SQLAlchemy resolves this relationship through Unit.base_unit.back_populates.

_AsciiJSONResponse.render  # Starlette's Response constructor calls render for the response body.
_BudgetedMember.writable  # io.RawIOBase exposes this method to consumers of the ZIP member stream.
RequestIdFilter  # logging.config.dictConfig loads this class by name from core/logging.json.
OpenerDirector.addheaders  # urllib's HTTP handler reads these default request headers.
Context.prec  # Decimal arithmetic reads the active context's precision.
