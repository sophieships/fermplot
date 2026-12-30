import { z } from 'zod';
import {
  CountSchema,
  DatetimeSchema,
  DigestSchema,
  QualitySchema,
  RunDataRevisionSchema,
  UuidSchema,
} from './common.schema';
import { EffectsEvidenceSchema } from './effects-evidence.schema';
import { RevisionSchema } from './experiments.schema';
import { PreparedSampleRoleSchema, PreparedStudySchema } from './prepared-study.schema';
import { SeriesQuerySchema, TableQuerySchema } from './scientific-queries.schema';
import {
  EventOccurrenceSchema,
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
  'effects:v1',
]);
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

const CompareCaptureSchema = z
  .object({
    input_revisions: z.array(RunDataRevisionSchema).min(1),
    catalog_fingerprint: DigestSchema,
    event_alignment: z
      .object({
        rule: z.enum(['earliest_timed_event', 'event_kind_occurrence']),
        event_kind: z.string().nullish(),
        occurrence: EventOccurrenceSchema.nullish(),
        label: z.string().nullish(),
        anchors: z.array(
          z
            .object({
              run_id: UuidSchema,
              event_type: z.string(),
              status: z.enum(['found', 'missing', 'missing_timestamp']),
              event_id: UuidSchema.nullable(),
              event_ts_utc: DatetimeSchema.nullable(),
              label: z.string().nullish(),
            })
            .strict()
        ),
      })
      .strict(),
  })
  .strict();

export type CompareCapture = z.infer<typeof CompareCaptureSchema>;

const TimeseriesSpecSchema = z
  .object({
    kind: z.literal('timeseries:v1'),
    schema_version: z.literal(1).default(1),
    title: TitleSchema,
    query: SeriesQuerySchema,
    compare_capture: CompareCaptureSchema.nullish(),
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

const COUNT_STATISTICS: readonly KpiStatistic[] = [
  'eligible_count',
  'candidate_count',
  'below_range_count',
  'within_range_count',
  'above_range_count',
];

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
    by_treatment: z.boolean().optional(),
  })
  .strict();

const EffectsSpecSchema = z.strictObject({
  kind: z.literal('effects:v1'),
  schema_version: z.literal(1).default(1),
  title: TitleSchema,
  experiment_id: UuidSchema,
  response_id: UuidSchema,
});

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
    EffectsSpecSchema,
  ])
  .superRefine((spec, ctx) => {
    if (spec.kind === 'kpi:v1') {
      if (spec.sample_role !== null && COUNT_STATISTICS.includes(spec.statistic)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['sample_role'],
          message: 'A role-scoped KPI names a descriptive statistic',
        });
      }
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

export const StoredArtifactSpecSchema = ArtifactSpecSchema.or(
  TimeseriesSpecSchema.extend({
    query: SeriesQuerySchema.safeExtend({ metric_ids: z.tuple([]) }),
  })
);

const OutsideCalibratedSpanNoteSchema = z.strictObject({
  code: z.literal('outside_calibrated_span'),
  lower_ph: z.string().min(1),
  upper_ph: z.string().min(1),
});

const SeriesEvidenceSchema = z
  .object({
    series_id: SeriesIdSchema,
    descriptor: SeriesDescriptorSchema,
    run_id: UuidSchema,
    /** The run's name as it stood at capture; renaming the run never relabels this chart. */
    run_label: z.string().min(1),
    run_condition: z
      .strictObject({
        key: z.string().min(1),
        label: z.string().min(1),
        order: z.array(z.union([z.number().finite(), z.string()])).min(1),
      })
      .nullish(),
    variable_name: z.string().min(1),
    variable_display_name: z.string().min(1),
    unit: z.string().nullable(),
    observation_origins: z.array(ObservationOriginSchema),
    times: z.array(z.number().finite()),
    timestamps: z.array(DatetimeSchema.nullable()),
    values: z.array(z.number().finite()),
    qualities: z.array(QualitySchema),
    reading_notes: z
      .record(z.string().regex(/^\d+$/), z.array(OutsideCalibratedSpanNoteSchema))
      .optional(),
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
  start_ts_utc: DatetimeSchema.nullable().optional(),
  end_ts_utc: DatetimeSchema.nullable().optional(),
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
    compare_capture: CompareCaptureSchema.nullish(),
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
    run_label: z.string().optional(),
    sample_role: PreparedSampleRoleSchema.nullable().optional(),
    block_label: z.string().nullable().optional(),
    value: z.number().finite(),
    analysis_run_id: UuidSchema,
    analysis_result_id: UuidSchema,
    input_manifest_id: UuidSchema,
  })
  .strict();

const KpiTreatmentSchema = z.strictObject({
  levels: z
    .array(
      z.strictObject({
        factor_version_id: UuidSchema,
        factor_name: z.string(),
        level: z.string(),
      })
    )
    .min(1),
  value: z.number().finite().nullable(),
  eligible_count: CountSchema,
  run_ids: z.array(UuidSchema),
});

export const KpiPayloadSchema = z
  .object({
    kind: z.literal('kpi:v1'),
    schema_version: z.literal(1),
    response_id: UuidSchema,
    response_label: z.string(),
    objective: z.string(),
    statistic: KpiStatisticSchema,
    block_label: z.string().nullable(),
    all_blocks: z.literal(true).optional(),
    sample_role: PreparedSampleRoleSchema.nullable(),
    value: z.number().finite().nullable(),
    unit_symbol: z.string().nullable(),
    candidate_count: CountSchema,
    eligible_count: CountSchema,
    exclusions: z.record(z.string(), CountSchema),
    contributors: z.array(KpiContributorSchema),
    treatments: z.array(KpiTreatmentSchema).optional(),
  })
  .strict();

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

export const EffectsPreviewPayloadSchema = z.strictObject({
  kind: z.literal('effects:v1'),
  schema_version: z.literal(1),
  response: EffectsEvidenceSchema,
  analysis_plan_revision: CountSchema,
  convention_version: CountSchema,
  model_version: CountSchema,
  inputs_digest: DigestSchema.nullable(),
});

export type EffectsPreviewPayload = z.infer<typeof EffectsPreviewPayloadSchema>;

const EffectsPayloadSchema = EffectsPreviewPayloadSchema.extend({
  capture_id: UuidSchema,
  cause: z.enum(['artifact', 'completion', 'plan_revision']),
});

export const ArtifactPayloadSchema = z.discriminatedUnion('kind', [
  SeriesPayloadSchema,
  ResponseTablePayloadSchema,
  KpiPayloadSchema,
  MarkdownPayloadSchema,
  EffectsPayloadSchema,
]);

export const ArtifactAttributionSchema = z.object({
  principal_id: UuidSchema,
  principal_type: z.enum(['user', 'service']),
  actor_name: z.string(),
  credential_kind: z.enum(['session', 'development', 'delegated']),
});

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

export type ArtifactKindName = z.infer<typeof ArtifactKindNameSchema>;
export type KpiStatistic = z.infer<typeof KpiStatisticSchema>;
export type NarrativeInline = z.infer<typeof NarrativeInlineSchema>;
export type NarrativeBlock = z.infer<typeof NarrativeBlockSchema>;
export type ArtifactSpec = z.infer<typeof ArtifactSpecSchema>;
export type SeriesEvidence = z.infer<typeof SeriesEvidenceSchema>;
export type SeriesPayload = z.infer<typeof SeriesPayloadSchema>;
export type ResponseTablePayload = z.infer<typeof ResponseTablePayloadSchema>;
export type KpiPayload = z.infer<typeof KpiPayloadSchema>;

export function kpiHasResult(payload: KpiPayload): boolean {
  return payload.value !== null || (payload.treatments?.some((row) => row.value !== null) ?? false);
}
export type ResolvedCitation = z.infer<typeof ResolvedCitationSchema>;
export type ArtifactPayload = z.infer<typeof ArtifactPayloadSchema>;
export type ArtifactRequestState = z.infer<typeof ArtifactRequestStateSchema>;
