import { RetainedRateContextSchema } from './experiment-responses.schema';
import { z } from 'zod';
import { CountSchema, DatetimeSchema, JsonValueSchema, UuidSchema } from './common.schema';
import { RecomputeRequestSchema, ScientificSpecV1Schema } from './experiment-responses.schema';
import { RevisionSchema } from './experiments.schema';
import {
  DigestSchema,
  FreshnessReasonSchema,
  RateIntervalSchema,
  ResolverReasonSchema,
  ReasonCodeSchema,
  RetainedScalarResultSchema,
  RetainedUnitSchema,
  RetainedWindowSchema,
} from './prepared-study.schema';
import { AcquisitionReadSchema } from './series.schema';

export const RefreshRequestSchema = RecomputeRequestSchema.safeExtend({
  retry_failed: z.boolean().optional(),
});
export type RefreshRequest = z.infer<typeof RefreshRequestSchema>;

const ResponseHistoryEntrySchema = z
  .object({
    job_id: UuidSchema,
    spec_version_id: UuidSchema,
    analysis_run_id: UuidSchema,
    analysis_result_id: UuidSchema,
    input_manifest_id: UuidSchema,
    created_at: DatetimeSchema,
    publication: z
      .object({ freshness_reasons: z.array(FreshnessReasonSchema) })
      .strict()
      .nullable(),
    rate_interval: RateIntervalSchema.optional(),
    science: z
      .object({
        spec: ScientificSpecV1Schema,
        rate: RetainedRateContextSchema.optional(),
        input_evidence: z
          .object({
            digest: DigestSchema,
            observation_count: CountSchema,
            provenance_count: CountSchema,
          })
          .strict(),
        scalar: RetainedScalarResultSchema,
        output_unit: RetainedUnitSchema.nullable(),
        units: z.array(RetainedUnitSchema),
        metric_id: UuidSchema,
        metric_name: z.string(),
        acquisition: AcquisitionReadSchema.nullable(),
        acquisition_reason: ReasonCodeSchema.nullable(),
        eligible_acquisition_count: CountSchema,
        output_unit_reason: ReasonCodeSchema.nullable(),
        window: RetainedWindowSchema,
        selected_count: CountSchema.max(25_000_000),
        resolver_exclusions: z.partialRecord(ResolverReasonSchema, CountSchema),
        run_origin_ts_utc: DatetimeSchema.nullable(),
        run_origin_kind: z.enum(['declared', 'derived']).nullable(),
      })
      .strict(),
    dependencies: z
      .object({
        run_data_revision: RevisionSchema,
        catalogue_epoch: RevisionSchema,
        plan_registration_id: UuidSchema,
        plan_digest: DigestSchema,
        evaluator_implementation_digest: DigestSchema,
        resolver_implementation_digest: DigestSchema,
      })
      .strict(),
    metadata: z
      .object({
        runtime_python: z.string(),
        runtime_implementation: z.string(),
        release: z.string().nullable(),
      })
      .strict(),
  })
  .strict();

const Identity = { experiment_id: UuidSchema, response_id: UuidSchema, run_id: UuidSchema };
export const ResponseHistorySchema = z
  .object({
    ...Identity,
    entries: z.array(ResponseHistoryEntrySchema).max(100),
    total: CountSchema,
    limit: z.number().int().min(1).max(100),
    offset: CountSchema,
  })
  .strict();
const ResponseFieldChangeSchema = z
  .object({
    path: z.string(),
    before: JsonValueSchema,
    after: JsonValueSchema,
  })
  .strict();
export const ResponseDiffSchema = z
  .object({
    ...Identity,
    before: ResponseHistoryEntrySchema,
    after: ResponseHistoryEntrySchema,
    scientific_changed: z.boolean(),
    scientific_changes: z.array(ResponseFieldChangeSchema),
    metadata_changes: z.array(ResponseFieldChangeSchema),
  })
  .strict();
export type ResponseHistoryEntry = z.infer<typeof ResponseHistoryEntrySchema>;
export type ResponseHistory = z.infer<typeof ResponseHistorySchema>;
export type ResponseDiff = z.infer<typeof ResponseDiffSchema>;
export type ResponseFieldChange = z.infer<typeof ResponseFieldChangeSchema>;
