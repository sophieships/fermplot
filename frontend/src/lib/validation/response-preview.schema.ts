import { RetainedRateContextSchema, RateApprovalSchema } from './experiment-responses.schema';
import { z } from 'zod';
import { DatetimeSchema, UuidSchema } from './common.schema';
import { ScientificSpecV1Schema } from './experiment-responses.schema';
import { RevisionSchema } from './experiments.schema';
import {
  DigestSchema,
  JsonValueSchema,
  ReasonCodeSchema,
  ResolverReasonSchema,
  RetainedScalarResultSchema,
  RetainedUnitSchema,
  RetainedWindowSchema,
} from './prepared-study.schema';
import { ResponseInputStudySchema } from './response-input-discovery.schema';
import { AcquisitionReadSchema } from './series.schema';

/**
 * Mirrors `backend/app/schemas/response_preview.py` and the retained records it reuses from
 * `backend/app/schemas/retained_inputs.py`. Every object is strict: a payload the server would
 * not produce must never render beside a saved result.
 */
export const PREVIEW_REQUEST_BYTES = 64 * 1024;
export const PREVIEW_TOTAL_SECONDS = 10;

const Count = z.number().int().nonnegative();

export const ResponsePreviewRequestSchema = z
  .object({ run_id: UuidSchema, spec: ScientificSpecV1Schema })
  .strict();

export const ConversionExpectationSchema = z
  .object({ source_unit_id: UuidSchema, input_value: z.string(), expected_value: z.string() })
  .strict();

export const PilotMetricApprovalSchema = z
  .object({
    metric_id: UuidSchema,
    canonical_unit_id: UuidSchema.nullable(),
    dimensionless: z.boolean(),
    source_unit_ids: z.array(UuidSchema),
    rationale: z.string(),
    conversions: z.array(ConversionExpectationSchema),
    rate_approvals: z.array(RateApprovalSchema).optional(),
  })
  .strict();

export const RetainedPlanIdentitySchema = z
  .object({
    schema_version: z.literal(1),
    plan_digest: DigestSchema,
    catalogue_digest: DigestSchema,
    reviewer: z.string(),
    reviewed_at: DatetimeSchema,
    consumed_approval: PilotMetricApprovalSchema,
  })
  .strict();

export const ScalarSnapshotContextSchema = z
  .object({
    schema_version: z.literal(1),
    workspace_id: UuidSchema,
    run_id: UuidSchema,
    run_revision: RevisionSchema,
    run_origin_ts_utc: DatetimeSchema.nullable(),
    run_origin_kind: z.enum(['declared', 'derived']).nullable(),
    catalogue_fingerprint: DigestSchema,
    catalogue_epoch: Count,
    plan: RetainedPlanIdentitySchema,
    spec: ScientificSpecV1Schema,
    rate: RetainedRateContextSchema.optional(),
    metric: z.record(JsonValueSchema),
    units: z.array(RetainedUnitSchema),
    acquisition: AcquisitionReadSchema.nullable(),
    acquisition_reason: ReasonCodeSchema.nullable(),
    eligible_acquisition_count: Count,
    output_unit_reason: ReasonCodeSchema.nullable(),
    window: RetainedWindowSchema,
    selected_count: Count.max(25_000_000),
    resolver_exclusions: z.record(ResolverReasonSchema, Count),
    result: RetainedScalarResultSchema,
    runtime_python: z.string(),
    runtime_implementation: z.string(),
    resolver_implementation_digest: DigestSchema,
  })
  .strict()
  .refine((context) => {
    if (context.spec.calculation.method !== 'rate:v1') return context.rate === undefined;
    if (!context.rate) return false;
    const { approval, relation } = context.rate;
    const parameters = context.spec.calculation.parameters;
    const sameApproval = (candidate: typeof approval) =>
      candidate.fit === approval.fit &&
      candidate.input_basis.unit_id === approval.input_basis.unit_id &&
      candidate.input_basis.dimensionless === approval.input_basis.dimensionless &&
      candidate.output_unit_id === approval.output_unit_id &&
      candidate.rationale === approval.rationale;
    return (
      approval.fit === parameters.fit &&
      approval.input_basis.unit_id === parameters.input_basis.unit_id &&
      approval.input_basis.dimensionless === parameters.input_basis.dimensionless &&
      approval.output_unit_id === context.spec.output.unit_id &&
      relation.output_unit_id === approval.output_unit_id &&
      relation.numerator_unit_id ===
        (approval.fit === 'linear' ? parameters.input_basis.unit_id : null) &&
      Boolean(context.plan.consumed_approval.rate_approvals?.some(sameApproval))
    );
  }, 'Frozen rate facts must match the specification and consumed approval.');

export const ScalarSourceEvidenceSchema = z
  .object({
    data_source_id: UuidSchema,
    uploaded_file_id: UuidSchema,
    role: z.enum(['original_upload', 'synthetic_truth']),
    sha256: DigestSchema,
    byte_length: Count,
  })
  .strict();

export const ResponsePreviewSchema = z
  .object({
    schema_version: z.literal(1),
    kind: z.literal('response_preview'),
    committed: z.literal(false),
    study: ResponseInputStudySchema,
    spec_digest: DigestSchema,
    plan_registration_id: UuidSchema,
    input_digest: DigestSchema,
    context_digest: DigestSchema,
    snapshot: ScalarSnapshotContextSchema,
    sources: z.array(ScalarSourceEvidenceSchema).max(1024),
  })
  .strict();

// `preview_refusal` in `backend/app/services/response_preview.py`, the bounding refusals the
// route raises before it, and the admission detail `admit_preparation` refuses with.
export const PreviewRefusalSchema = z.object({
  detail: z.object({
    code: z.string(),
    scope: z.enum(['workspace', 'principal']).optional(),
    limit: Count.optional(),
  }),
});

export type ResponsePreviewRequest = z.infer<typeof ResponsePreviewRequestSchema>;
export type ScalarSnapshotContext = z.infer<typeof ScalarSnapshotContextSchema>;
export type ScalarSourceEvidence = z.infer<typeof ScalarSourceEvidenceSchema>;
export type ResponsePreview = z.infer<typeof ResponsePreviewSchema>;
