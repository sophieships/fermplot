import { z } from 'zod';
import { UuidSchema } from './common.schema';
import {
  ConditionDecimalSchema,
  ConditionKindSchema,
  ReplicateKindSchema,
} from './experiment-design.schema';
import {
  DigestSchema,
  MembershipSchema,
  PreparedSampleRoleSchema,
  PreparedResponseSchema,
  PreparedSelectionSchema,
  PreparedSpecSchema,
  PreparedTotalsSchema,
  RetainedUnitSchema,
} from './prepared-study.schema';
import { RevisionSchema } from './experiments.schema';

/**
 * Mirrors `backend/app/schemas/study_summary.py`. The server computes every number here from
 * the complete cohort; the UI formats them and never recomputes a statistic or a rank.
 */
export const ExclusionReasonSchema = z.enum([
  'reference',
  'archived',
  'unplanned',
  'blank',
  'unclassified',
  'stale',
  'uncomputed',
  'unavailable',
  'missing',
  'incompatible',
  'ambiguous',
]);

const Count = z.number().int().nonnegative();
const FiniteOrNull = z.number().finite().nullable();

export const SummaryOptionsSchema = z
  .object({
    factor_id: UuidSchema.nullable(),
    second_factor_id: UuidSchema.nullable().optional(),
    condition_kind: ConditionKindSchema.nullable(),
  })
  .strict();

export const RunStatisticsSchema = z
  .object({
    run_count: Count,
    minimum: FiniteOrNull,
    median: FiniteOrNull,
    maximum: FiniteOrNull,
    mean: FiniteOrNull,
  })
  .strict();

export const RoleStatisticsSchema = z
  .object({
    sample_role: z.enum(['treatment', 'control']),
    statistics: RunStatisticsSchema,
  })
  .strict();

export const RangeCountsSchema = z.object({ below: Count, within: Count, above: Count }).strict();

export const BlockSummarySchema = z
  .object({
    block_label: z.string().nullable(),
    candidate_count: Count,
    exclusions: z.record(ExclusionReasonSchema, Count),
    statistics: RunStatisticsSchema,
    roles: z.array(RoleStatisticsSchema),
    range_counts: RangeCountsSchema.nullable(),
  })
  .strict();

export const FactorValueSummarySchema = z
  .object({
    block_label: z.string().nullable(),
    factor_version_id: UuidSchema,
    factor_name: z.string(),
    value_numeric: ConditionDecimalSchema.nullable(),
    value_categorical: z.string().nullable(),
    unit_id: UuidSchema.nullable(),
    dimensionless: z.boolean(),
    statistics: RunStatisticsSchema,
    roles: z.array(RoleStatisticsSchema),
  })
  .strict();

export const FactorSummarySchema = z
  .object({
    factor_id: UuidSchema,
    condition_kind: ConditionKindSchema,
    missing_condition_count: Count,
    groups: z.array(FactorValueSummarySchema),
  })
  .strict();

export const SummaryMemberSchema = z
  .object({
    run_id: UuidSchema,
    value: z.number().finite(),
    analysis_run_id: UuidSchema,
    analysis_result_id: UuidSchema,
    input_manifest_id: UuidSchema,
    rank: z.number().int().min(1).nullable(),
    score: z.string().nullable(),
  })
  .strict();

export const SummaryPlotConditionSchema = z
  .object({
    factor_version_id: UuidSchema,
    factor_name: z.string(),
    value_numeric: ConditionDecimalSchema.nullable(),
    value_categorical: z.string().nullable(),
    unit_id: UuidSchema.nullable(),
    dimensionless: z.boolean(),
  })
  .strict();

export const SummaryPlotPointSchema = z
  .object({
    run_id: UuidSchema,
    value: z.number().finite(),
    analysis_run_id: UuidSchema,
    analysis_result_id: UuidSchema,
    input_manifest_id: UuidSchema,
    primary: SummaryPlotConditionSchema.nullable(),
    secondary: SummaryPlotConditionSchema.nullable(),
  })
  .strict();

export const SummaryPlotSchema = z.object({ points: z.array(SummaryPlotPointSchema) }).strict();

export const ResponseSummarySchema = z
  .object({
    response: PreparedResponseSchema,
    output_unit: RetainedUnitSchema.nullable(),
    candidate_count: Count,
    eligible_count: Count,
    exclusions: z.record(ExclusionReasonSchema, Count),
    blocks: z.array(BlockSummarySchema),
    factor: FactorSummarySchema.nullable(),
    members: z.array(SummaryMemberSchema),
    plot: SummaryPlotSchema.nullable().optional(),
  })
  .strict();

export const SummaryRunContextSchema = z
  .object({
    id: UuidSchema,
    name: z.string(),
    data_revision: RevisionSchema,
    membership: MembershipSchema,
    archived: z.boolean(),
    reference_label: z.string().nullable(),
    reference_removed: z.boolean(),
    sample_role: PreparedSampleRoleSchema.nullable(),
    block_label: z.string().nullable(),
    replicate_group: z.string().nullable(),
    replicate_kind: ReplicateKindSchema.nullable(),
  })
  .strict();

export const PreparedSummarySchema = z
  .object({
    schema_version: z.literal(1),
    experiment_id: UuidSchema,
    experiment_name: z.string(),
    record_revision: RevisionSchema,
    context_revision: RevisionSchema,
    catalogue_epoch: RevisionSchema,
    active_plan_id: UuidSchema.nullable(),
    active_plan_digest: DigestSchema.nullable(),
    selection: PreparedSelectionSchema,
    options: SummaryOptionsSchema,
    totals: PreparedTotalsSchema,
    runs: z.array(SummaryRunContextSchema),
    specs: z.array(PreparedSpecSchema),
    responses: z.array(ResponseSummarySchema),
  })
  .strict();

export type ExclusionReason = z.infer<typeof ExclusionReasonSchema>;
export type SummaryOptions = z.infer<typeof SummaryOptionsSchema>;
export type RunStatistics = z.infer<typeof RunStatisticsSchema>;
export type RoleStatistics = z.infer<typeof RoleStatisticsSchema>;
export type RangeCounts = z.infer<typeof RangeCountsSchema>;
export type BlockSummary = z.infer<typeof BlockSummarySchema>;
export type FactorValueSummary = z.infer<typeof FactorValueSummarySchema>;
export type FactorSummary = z.infer<typeof FactorSummarySchema>;
export type SummaryMember = z.infer<typeof SummaryMemberSchema>;
export type ResponseSummary = z.infer<typeof ResponseSummarySchema>;
export type SummaryRunContext = z.infer<typeof SummaryRunContextSchema>;
export type PreparedSummary = z.infer<typeof PreparedSummarySchema>;

export type SummaryPlotCondition = z.infer<typeof SummaryPlotConditionSchema>;
export type SummaryPlotPoint = z.infer<typeof SummaryPlotPointSchema>;
