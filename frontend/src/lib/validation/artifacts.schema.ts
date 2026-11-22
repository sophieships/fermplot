import { z } from 'zod';
import {
  CountSchema,
  DatetimeSchema,
  QualitySchema,
  RunDataRevisionSchema,
  UuidSchema,
} from './common.schema';
import { RevisionSchema } from './experiments.schema';
import {
  DigestSchema,
  PreparedSampleRoleSchema,
  PreparedStudySchema,
} from './prepared-study.schema';
import { SeriesQuerySchema, TableQuerySchema } from './scientific-queries.schema';
import {
  ObservationOriginSchema,
  SeriesDescriptorSchema,
  SeriesFrameSchema,
  SeriesIdSchema,
  SeriesRepresentationSchema,
  SeriesViewSchema,
} from './series.schema';

/**
 * The shared fixtures under `docs/contracts/fixtures/artifact-payloads/` are validated by
 * this and the server, so a payload one
 * side accepts and the other refuses is a contract break rather than a display bug.
 */
export const RENDERER_PROFILE = 'interactive-v1';
/**
 * The payload-schema build this client has closed schemas for, and the set it will render.
 * Renderer compatibility is the build, not the capture profile: the same stored bytes are
 * drawn interactively and for publication, and only the schema they were written under
 * decides whether this client may read them (`SUPPORTED_PAYLOAD_BUILDS` in the backend).
 */
export const PAYLOAD_SCHEMA_BUILD = 'artifact-payload-1';
export const SUPPORTED_PAYLOAD_BUILDS: readonly string[] = [PAYLOAD_SCHEMA_BUILD];
const NARRATIVE_BYTES = 16 * 1024;
export const ARTIFACT_PAGE_DEFAULT = 25;
export const TITLE_MAX = 200;
export const CAPTION_MAX = 500;

export const ArtifactKindNameSchema = z.enum([
  'timeseries:v1',
  'response_table:v1',
  'kpi:v1',
  'markdown:v1',
]);
const ArtifactStateSchema = z.enum(['active', 'archived']);
const DataStateSchema = z.enum(['fresh', 'stale', 'unavailable']);
const DefinitionStateSchema = z.enum(['current', 'older_version']);
const RenderStateSchema = z.enum(['supported', 'unsupported']);
export const KpiStatisticSchema = z.enum([
  'run_count',
  'minimum',
  'median',
  'maximum',
  'mean',
  'eligible_count',
  'candidate_count',
  'below_range_count',
  'within_range_count',
  'above_range_count',
]);
export const DataStateReasonSchema = z.enum([
  'run_changed',
  'catalogue_changed',
  'context_changed',
  'spec_changed',
  'method_changed',
  'resolver_changed',
  'plan_changed',
  'result_changed',
  'run_archived',
  'experiment_archived',
  'source_removed',
  'citation_removed',
]);

const TEXT_MAX = 2000;

const TextNodeSchema = z
  .object({ type: z.literal('text'), value: z.string().min(1).max(TEXT_MAX) })
  .strict();
const EmphasisNodeSchema = z
  .object({
    type: z.literal('emphasis'),
    strong: z.boolean().default(false),
    value: z.string().min(1).max(TEXT_MAX),
  })
  .strict();
const CodeNodeSchema = z
  .object({ type: z.literal('code'), value: z.string().min(1).max(TEXT_MAX) })
  .strict();
const CitationNodeSchema = z
  .object({
    type: z.literal('citation'),
    materialization_id: UuidSchema,
    label: z.string().min(1).max(120).nullable().default(null),
  })
  .strict();

const NarrativeInlineSchema = z.discriminatedUnion('type', [
  TextNodeSchema,
  EmphasisNodeSchema,
  CodeNodeSchema,
  CitationNodeSchema,
]);

const HeadingNodeSchema = z
  .object({
    type: z.literal('heading'),
    level: z.number().int().min(1).max(4),
    content: z.array(NarrativeInlineSchema).min(1).max(64),
  })
  .strict();
const ParagraphNodeSchema = z
  .object({
    type: z.literal('paragraph'),
    content: z.array(NarrativeInlineSchema).min(1).max(256),
  })
  .strict();
const ListNodeSchema = z
  .object({
    type: z.literal('list'),
    ordered: z.boolean().default(false),
    items: z.array(z.array(NarrativeInlineSchema).min(1)).min(1).max(64),
  })
  .strict();

const NarrativeBlockSchema = z.discriminatedUnion('type', [
  HeadingNodeSchema,
  ParagraphNodeSchema,
  ListNodeSchema,
]);

const TitleSchema = z.string().min(1).max(TITLE_MAX);

const TimeseriesSpecSchema = z
  .object({
    kind: z.literal('timeseries:v1'),
    schema_version: z.literal(1).default(1),
    title: TitleSchema,
    query: SeriesQuerySchema,
  })
  .strict();

const ResponseTableSpecSchema = z
  .object({
    kind: z.literal('response_table:v1'),
    schema_version: z.literal(1).default(1),
    title: TitleSchema,
    query: TableQuerySchema,
  })
  .strict();

const COUNT_STATISTICS = ['eligible_count', 'candidate_count'] as const;
const RANGE_STATISTICS = ['below_range_count', 'within_range_count', 'above_range_count'] as const;

const KpiSpecObjectSchema = z
  .object({
    kind: z.literal('kpi:v1'),
    schema_version: z.literal(1).default(1),
    title: TitleSchema,
    query: TableQuerySchema,
    response_id: UuidSchema,
    statistic: KpiStatisticSchema,
    block_label: z.string().min(1).max(120).nullable().default(null),
    sample_role: z.enum(['treatment', 'control']).nullable().default(null),
  })
  .strict();

/** A role scopes only the descriptive five, and a range count is always per declared block. */
function refineKpiScope(
  spec: { statistic: KpiStatistic; block_label: string | null; sample_role: string | null },
  ctx: z.RefinementCtx
): void {
  const counted: readonly string[] = [...COUNT_STATISTICS, ...RANGE_STATISTICS];
  if (spec.sample_role !== null && counted.includes(spec.statistic)) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['sample_role'],
      message: 'A role-scoped KPI names a descriptive statistic',
    });
  }
  if (
    (RANGE_STATISTICS as readonly string[]).includes(spec.statistic) &&
    spec.block_label === null
  ) {
    ctx.addIssue({
      code: z.ZodIssueCode.custom,
      path: ['block_label'],
      message: 'Range counts are reported per declared block',
    });
  }
}

const MarkdownSpecSchema = z
  .object({
    kind: z.literal('markdown:v1'),
    schema_version: z.literal(1).default(1),
    title: TitleSchema,
    blocks: z.array(NarrativeBlockSchema).min(1).max(128),
  })
  .strict();

export const ArtifactSpecSchema = z
  .discriminatedUnion('kind', [
    TimeseriesSpecSchema,
    ResponseTableSpecSchema,
    KpiSpecObjectSchema,
    MarkdownSpecSchema,
  ])
  .superRefine((spec, ctx) => {
    if (spec.kind === 'kpi:v1') {
      refineKpiScope(spec, ctx);
      for (const field of [
        'factor_version_ids',
        'condition_kind',
        'sort',
        'group_by',
        'value_filter',
      ] as const) {
        if (spec.query[field] != null)
          ctx.addIssue({
            code: z.ZodIssueCode.custom,
            path: ['query', field],
            message: 'Table controls do not apply to KPI summaries',
          });
      }
    }
  });


const SeriesEvidenceSchema = z
  .object({
    series_id: SeriesIdSchema,
    descriptor: SeriesDescriptorSchema,
    run_id: UuidSchema,
    /** The run's name as it stood at capture; renaming the run never relabels this chart. */
    run_label: z.string().min(1),
    variable_name: z.string().min(1),
    variable_display_name: z.string().min(1),
    unit: z.string().nullable(),
    observation_origins: z.array(ObservationOriginSchema),
    times: z.array(z.number().finite()),
    timestamps: z.array(DatetimeSchema.nullable()),
    values: z.array(z.number().finite()),
    qualities: z.array(QualitySchema),
    gap_after: z.array(z.boolean()),
    median_interval_hours: z.number().finite().nullable(),
    original_point_count: CountSchema,
    retained_point_count: CountSchema,
    excluded_point_count: CountSchema,
    frame: SeriesFrameSchema,
    anchor_event_type: z.string().nullable(),
  })
  .strict()
  .superRefine((series, ctx) => {
    const lengths = new Set([
      series.observation_origins.length,
      series.times.length,
      series.timestamps.length,
      series.values.length,
      series.qualities.length,
      series.gap_after.length,
      series.retained_point_count,
    ]);
    if (lengths.size !== 1) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['times'],
        message: 'Every series coordinate must have the same length',
      });
    }
    if (series.original_point_count !== series.retained_point_count + series.excluded_point_count) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['original_point_count'],
        message: 'Retained and excluded points must account for the original count',
      });
    }
    if (series.times.some((time, index) => index > 0 && time < series.times[index - 1])) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['times'],
        message: 'points must be sorted by time_hours',
      });
    }
  });

const QueryRunContextSchema = z
  .object({
    run_id: UuidSchema,
    origin_ts_utc: DatetimeSchema.nullable(),
    origin_kind: z.string().nullable(),
    view: SeriesViewSchema,
  })
  .strict();

const RunComparisonMissingSeriesSchema = z.object({
  descriptor: SeriesDescriptorSchema.nullable(),
  run_id: UuidSchema,
  variable_name: z.string().min(1),
  reason: z.enum([
    'no_numeric_measurements',
    'missing_anchor',
    'missing_absolute_timestamps',
    'ineligible_observations',
  ]),
});

const RunEventSummarySchema = z.object({
  id: z.string().min(1),
  event_type: z.string().min(1),
  event_ts_utc: z.string().nullable().optional(),
  time_source: z.string().min(1),
  description: z.string().nullable().optional(),
  created_at: z.string(),
  created_by: z.string().min(1).nullable().optional(),
});

/**
 * Anchored by `start_time_hours` (elapsed) or `start_ts_utc` (wall clock); both are optional
 * on the wire and readers fall back between them (`ProcessPhaseRead`).
 */
const ProcessPhaseSchema = z.object({
  id: z.string().min(1),
  run_id: z.string().min(1),
  phase_type: z.string().min(1),
  start_ts_utc: z.string().nullable().optional(),
  end_ts_utc: z.string().nullable().optional(),
  start_time_hours: z.number().finite().nullable().optional(),
  end_time_hours: z.number().finite().nullable().optional(),
  description: z.string().nullable().optional(),
});

/**
 * One retained source the saved series was parsed from. Only source-backed observations
 * pin a source; a manually entered point carries its `manual_entry` origin instead.
 */
const SourceEvidenceSchema = z
  .object({ data_source_id: UuidSchema, sha256: DigestSchema })
  .strict();

export const SeriesPayloadSchema = z
  .object({
    kind: z.literal('timeseries:v1'),
    schema_version: z.literal(1),
    sources: z.array(SourceEvidenceSchema),
    series_representation: SeriesRepresentationSchema,
    catalog_fingerprint: DigestSchema,
    catalogue_epoch: RevisionSchema,
    input_revisions: z.array(RunDataRevisionSchema),
    runs: z.array(QueryRunContextSchema),
    reduction_algorithm: z.literal('minmax'),
    reduction_version: z.number().int().positive(),
    point_budget: z.number().int().positive(),
    discovered_series: CountSchema,
    original_point_count: CountSchema,
    retained_point_count: CountSchema,
    excluded_point_count: CountSchema,
    series: z.array(SeriesEvidenceSchema),
    missing_series: z.array(RunComparisonMissingSeriesSchema),
    quality_filter: z.array(QualitySchema),
    events: z.record(UuidSchema, z.array(RunEventSummarySchema)).nullable().default(null),
    phases: z.record(UuidSchema, z.array(ProcessPhaseSchema)).nullable().default(null),
  })
  .strict();

export const ResponseTablePayloadSchema = z
  .object({
    kind: z.literal('response_table:v1'),
    schema_version: z.literal(1),
    matrix: PreparedStudySchema,
  })
  .strict();

const KpiContributorSchema = z
  .object({
    run_id: UuidSchema,
    sample_role: PreparedSampleRoleSchema.nullable(),
    block_label: z.string().nullable(),
    value: z.number().finite(),
    analysis_run_id: UuidSchema,
    analysis_result_id: UuidSchema,
    input_manifest_id: UuidSchema,
  })
  .strict();

export const KpiPayloadSchema = z
  .object({
    kind: z.literal('kpi:v1'),
    schema_version: z.literal(1),
    response_id: UuidSchema,
    response_label: z.string(),
    objective: z.string(),
    statistic: KpiStatisticSchema,
    block_label: z.string().nullable(),
    sample_role: PreparedSampleRoleSchema.nullable(),
    value: z.number().finite().nullable(),
    unit_symbol: z.string().nullable(),
    candidate_count: CountSchema,
    eligible_count: CountSchema,
    exclusions: z.record(z.string(), CountSchema),
    contributors: z.array(KpiContributorSchema),
  })
  .strict();

/** One diagnostic the capture recorded, as `artifact_kinds` writes it. */
const ArtifactWarningSchema = z.object({
  code: z.string().min(1),
  message: z.string().min(1),
  detail: z.record(z.string(), z.unknown()).nullish(),
});

const ResolvedCitationSchema = z
  .object({
    materialization_id: UuidSchema,
    artifact_id: UuidSchema,
    version_id: UuidSchema,
    label: z.string().nullable(),
    payload_hash: DigestSchema,
  })
  .strict();

const MarkdownPayloadSchema = z
  .object({
    kind: z.literal('markdown:v1'),
    schema_version: z.literal(1),
    blocks: z.array(NarrativeBlockSchema),
    citations: z.array(ResolvedCitationSchema),
    narrative_bytes: z.number().int().min(1).max(NARRATIVE_BYTES),
  })
  .strict();

export const ArtifactPayloadSchema = z.discriminatedUnion('kind', [
  SeriesPayloadSchema,
  ResponseTablePayloadSchema,
  KpiPayloadSchema,
  MarkdownPayloadSchema,
]);

export const ArtifactFreshnessSchema = z
  .object({
    data_state: DataStateSchema,
    definition_state: DefinitionStateSchema,
    render_state: RenderStateSchema,
    reasons: z.array(DataStateReasonSchema).default([]),
  })
  .strict();

const ArtifactKindReadSchema = z
  .object({
    kind: ArtifactKindNameSchema,
    title: z.string().min(1),
    spec_schema_version: z.literal(1),
    payload_schema_version: z.literal(1),
    renderer_profile: z.string().min(1),
    renderer_build: z.string().min(1),
    supports_async_preparation: z.boolean(),
    spec_schema: z.record(z.string(), z.unknown()),
    payload_schema: z.record(z.string(), z.unknown()),
  })
  .strict();

export const ArtifactKindsReadSchema = z
  .object({ schema_version: z.literal(1), kinds: z.array(ArtifactKindReadSchema) })
  .strict();

export const ArtifactAttributionSchema = z
  .object({
    principal_id: UuidSchema,
    principal_type: z.enum(['user', 'service']),
    actor_name: z.string(),
    credential_kind: z.enum(['session', 'api_key', 'development', 'delegated']),
  })
  .strict();

const ArtifactVersionReadSchema = z
  .object({
    id: UuidSchema,
    artifact_id: UuidSchema,
    kind: ArtifactKindNameSchema,
    version_number: z.number().int().positive(),
    title: z.string(),
    definition_hash: DigestSchema,
    spec: ArtifactSpecSchema,
    author: ArtifactAttributionSchema,
    created_at: DatetimeSchema,
  })
  .strict();

export const ArtifactDependencyReadSchema = z
  .object({
    edge_kind: z.enum([
      'run',
      'acquisition',
      'data_source',
      'experiment',
      'response_result',
      'materialization',
    ]),
    run_id: UuidSchema.nullable().default(null),
    acquisition_id: UuidSchema.nullable().default(null),
    data_source_id: UuidSchema.nullable().default(null),
    source_sha256: DigestSchema.nullable().default(null),
    experiment_id: UuidSchema.nullable().default(null),
    response_id: UuidSchema.nullable().default(null),
    spec_version_id: UuidSchema.nullable().default(null),
    analysis_run_id: UuidSchema.nullable().default(null),
    analysis_result_id: UuidSchema.nullable().default(null),
    scientific_input_manifest_id: UuidSchema.nullable().default(null),
    materialization_id: UuidSchema.nullable().default(null),
    data_revision: z.number().int().nullable().default(null),
    context_revision: z.number().int().nullable().default(null),
    catalogue_epoch: z.number().int().nullable().default(null),
    digest: z.string().nullable().default(null),
  })
  .strict();

const ArtifactManifestReadSchema = z
  .object({
    id: UuidSchema,
    manifest_kind: z.enum(['series_selection:v1', 'prepared_study:v1', 'citations:v1']),
    schema_version: z.literal(1),
    root_sha256: DigestSchema,
    selection: z.record(z.string(), z.unknown()),
    catalog_fingerprint: DigestSchema.nullable(),
    catalogue_epoch: z.number().int().nullable(),
    discovered_series_count: z.number().int().nullable(),
    original_point_count: z.number().int().nullable(),
    retained_point_count: z.number().int().nullable(),
    reduction_algorithm: z.string().nullable(),
    reduction_version: z.number().int().nullable(),
    dependencies: z.array(ArtifactDependencyReadSchema),
  })
  .strict();

/**
 * `payload` stays an opaque record here and is parsed with {@link ArtifactPayloadSchema}
 * only when the renderer is asked for it: a payload the client cannot validate is the
 * `render_state=unsupported` case, which must still show its identity and provenance.
 */
export const ArtifactMaterializationReadSchema = z
  .object({
    id: UuidSchema,
    artifact_id: UuidSchema,
    version_id: UuidSchema,
    payload: z.record(z.string(), z.unknown()),
    payload_bytes: z.number().int().positive(),
    payload_hash: DigestSchema,
    presentation_hash: DigestSchema,
    input_vector_hash: DigestSchema,
    warnings: z.array(ArtifactWarningSchema),
    renderer_profile: z.string().min(1),
    renderer_build: z.string().min(1),
    captured_at: DatetimeSchema,
    created_at: DatetimeSchema,
    input_manifest: ArtifactManifestReadSchema,
    freshness: ArtifactFreshnessSchema,
  })
  .strict();

const ScopeCount = z.number().int().positive().nullable();

export const ArtifactScopeSchema = z
  .object({
    run_count: ScopeCount,
    metric_count: ScopeCount,
    response_count: ScopeCount,
    citation_count: ScopeCount,
  })
  .strict();

export const ArtifactReadSchema = z
  .object({
    id: UuidSchema,
    kind: ArtifactKindNameSchema,
    title: z.string(),
    state: ArtifactStateSchema,
    record_revision: z.number().int().positive(),
    version_count: CountSchema,
    head_version_id: UuidSchema.nullable(),
    head_materialization_id: UuidSchema.nullable(),
    creator: ArtifactAttributionSchema,
    created_at: DatetimeSchema,
    archived_at: DatetimeSchema.nullable(),
    freshness: ArtifactFreshnessSchema.nullable(),
    scope: ArtifactScopeSchema.nullable(),
  })
  .strict();

export const ArtifactPageSchema = z
  .object({
    schema_version: z.literal(1),
    items: z.array(ArtifactReadSchema),
    next_cursor: z.string().nullable(),
  })
  .strict();

export const ArtifactVersionPageSchema = z
  .object({
    schema_version: z.literal(1),
    items: z.array(ArtifactVersionReadSchema),
    next_cursor: z.string().nullable(),
  })
  .strict();

export const ArtifactDetailSchema = z
  .object({
    schema_version: z.literal(1),
    artifact: ArtifactReadSchema,
    head_version: ArtifactVersionReadSchema.nullable(),
    head_materialization: ArtifactMaterializationReadSchema.nullable(),
  })
  .strict();

export const ArtifactPreviewReadSchema = z
  .object({
    schema_version: z.literal(1),
    kind: ArtifactKindNameSchema,
    definition_hash: DigestSchema,
    input_vector_hash: DigestSchema,
    payload: z.record(z.string(), z.unknown()),
    payload_bytes: z.number().int().positive(),
    warnings: z.array(ArtifactWarningSchema),
    renderer_profile: z.string().min(1),
    renderer_build: z.string().min(1),
    captured_at: DatetimeSchema,
  })
  .strict();

const ArtifactRequestStateSchema = z.enum([
  'queued',
  'running',
  'succeeded',
  'failed',
  'cancelled',
]);
export const OpenArtifactRequestStateSchema = ArtifactRequestStateSchema.extract([
  'queued',
  'running',
]);
export const TerminalArtifactRequestStateSchema = ArtifactRequestStateSchema.extract([
  'succeeded',
  'failed',
  'cancelled',
]);

export const ArtifactRequestReadSchema = z
  .object({
    id: UuidSchema,
    artifact_id: UuidSchema,
    target_version_id: UuidSchema,
    kind: ArtifactKindNameSchema,
    state: ArtifactRequestStateSchema,
    failure_code: z.string().nullable(),
    attempt_count: z.number().int().min(0).max(3),
    materialization_id: UuidSchema.nullable(),
    control_revision: z.number().int().positive(),
    cancel_requested_at: DatetimeSchema.nullable(),
    created_at: DatetimeSchema,
    finished_at: DatetimeSchema.nullable(),
  })
  .strict();

export const ArtifactRequestPageSchema = z
  .object({
    schema_version: z.literal(1),
    items: z.array(ArtifactRequestReadSchema),
    next_cursor: z.string().nullable(),
  })
  .strict();

export const ArtifactReceiptSchema = z
  .object({
    receipt_id: UuidSchema,
    operation: z.string().min(1),
    idempotency_key: z.string().min(1),
    status_code: z.number().int(),
    committed_at: DatetimeSchema,
    result: z
      .object({
        kind: z.enum(['artifact', 'artifact_request']),
        id: UuidSchema,
        record_revision: RevisionSchema,
      })
      .strict(),
  })
  .strict();

export type ArtifactKindName = z.infer<typeof ArtifactKindNameSchema>;
export type ArtifactState = z.infer<typeof ArtifactStateSchema>;
export type DataState = z.infer<typeof DataStateSchema>;
export type DataStateReason = z.infer<typeof DataStateReasonSchema>;
export type PreparationMode = 'inline' | 'async';
export type KpiStatistic = z.infer<typeof KpiStatisticSchema>;
export type NarrativeInline = z.infer<typeof NarrativeInlineSchema>;
export type NarrativeBlock = z.infer<typeof NarrativeBlockSchema>;
export type ArtifactSpec = z.infer<typeof ArtifactSpecSchema>;
export type SeriesEvidence = z.infer<typeof SeriesEvidenceSchema>;
export type SeriesPayload = z.infer<typeof SeriesPayloadSchema>;
export type ResponseTablePayload = z.infer<typeof ResponseTablePayloadSchema>;
export type KpiPayload = z.infer<typeof KpiPayloadSchema>;
export type ResolvedCitation = z.infer<typeof ResolvedCitationSchema>;
export type ArtifactPayload = z.infer<typeof ArtifactPayloadSchema>;
export type ArtifactFreshness = z.infer<typeof ArtifactFreshnessSchema>;
export type ArtifactKindsRead = z.infer<typeof ArtifactKindsReadSchema>;
export type ArtifactAttribution = z.infer<typeof ArtifactAttributionSchema>;
export type ArtifactVersionRead = z.infer<typeof ArtifactVersionReadSchema>;
export type ArtifactScope = z.infer<typeof ArtifactScopeSchema>;
export type ArtifactMaterializationRead = z.infer<typeof ArtifactMaterializationReadSchema>;
export type ArtifactRead = z.infer<typeof ArtifactReadSchema>;
export type ArtifactPage = z.infer<typeof ArtifactPageSchema>;
export type ArtifactVersionPage = z.infer<typeof ArtifactVersionPageSchema>;
export type ArtifactDetail = z.infer<typeof ArtifactDetailSchema>;
export type ArtifactPreviewRead = z.infer<typeof ArtifactPreviewReadSchema>;
export type ArtifactRequestState = z.infer<typeof ArtifactRequestStateSchema>;
export type ArtifactRequestRead = z.infer<typeof ArtifactRequestReadSchema>;
export type ArtifactRequestPage = z.infer<typeof ArtifactRequestPageSchema>;
export type ArtifactReceipt = z.infer<typeof ArtifactReceiptSchema>;
