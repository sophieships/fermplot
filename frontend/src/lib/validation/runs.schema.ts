import { z } from 'zod';
import { RunStatus } from '@/lib/run-status';
import {
  changeReasonPayloadShape,
  DataRevisionSchema,
  DatetimeSchema,
  QualitySchema,
  UuidSchema,
  validateRequiredChangeReason,
} from './common.schema';
import { OrganismCodeSchema } from './organisms.schema';
import { EventKindCodeSchema, EventOccurrenceSchema } from './series.schema';

export const MAX_COMPARISON_RUNS = 12;
export const MAX_TREATMENT_RUNS = 48;
export const MAX_TREATMENTS = 12;
export const MAX_OVERLAY_METRICS = 2;
export const RUN_COMPARISON_LIMIT_MESSAGE = `Per run and Clock time accept up to ${MAX_COMPARISON_RUNS} runs.`;
export const TREATMENT_COMPARISON_LIMIT_MESSAGE = `Treatment comparisons accept up to ${MAX_TREATMENT_RUNS} runs and ${MAX_TREATMENTS} treatments.`;
export const LIVE_SERIES_REPRESENTATION = 'acquisition-v2' as const;
export const RunStatusSchema = z.enum(RunStatus);

/** Anything else is a 422. */
export const RunSortFieldSchema = z.enum([
  'name',
  'status',
  'start_time',
  'end_time',
  'duration_hours',
  'created_at',
  'program',
  'site',
  'scale_l',
  'strain',
  'medium',
  'experiment_name',
]);
export type RunSortField = z.infer<typeof RunSortFieldSchema>;

export const RunSortOrderSchema = z.enum(['asc', 'desc']);
export type RunSortOrder = z.infer<typeof RunSortOrderSchema>;

/** `archived` is set by DELETE, not PATCH: a PATCH only restores an archived run. */
const RunPatchStatusSchema = z.enum(['draft', 'completed']);

/** `description: null` clears the field; `""` is refused so no run stores an empty one. */
export const RunUpdateSchema = z
  .object({
    // Trim before measuring: the parsed body is what is sent, and the server applies
    // `max_length=255` to the trimmed string.
    name: z.string().trim().max(255).min(1).optional(),
    description: z.string().min(1).nullable().optional(),
    status: RunPatchStatusSchema.optional(),
    origin_ts_utc: DatetimeSchema.optional(),
    organism_code: OrganismCodeSchema.nullable().optional(),
    strain: z.string().trim().min(1).max(200).nullable().optional(),
    ...changeReasonPayloadShape,
  })
  .strict()
  .superRefine((body, context) => {
    validateRequiredChangeReason(body, context);
    // Check values, not just keys: zod keeps an explicitly-undefined key and
    // `JSON.stringify` drops it, so `{ name: undefined }` would PATCH `{}`.
    const hasRunField = Object.entries(body).some(
      ([key, value]) =>
        key !== 'change_reason' && key !== 'change_reason_note' && value !== undefined
    );
    if (!hasRunField) {
      context.addIssue({
        code: 'custom',
        message: 'at least one run field must be provided',
      });
    }
  });

// Both mirror the summary route's caps; a larger request is a 422.
export const MAX_SUMMARY_COLUMNS = 6;

const RunComparisonAlignmentModeSchema = z.enum(['relative', 'absolute']);
const RunComparisonCompatibilityModeSchema = z.enum(['warn', 'strict']);
export const ComparisonGroupSchema = z.enum(['run', 'treatment']);
export type ComparisonGroup = z.infer<typeof ComparisonGroupSchema>;

export function comparisonRunLimit(group: ComparisonGroup): number {
  return group === 'treatment' ? MAX_TREATMENT_RUNS : MAX_COMPARISON_RUNS;
}

export const MAX_COMPARISON_AT_TIMES = 32;
export const COMPARISON_HOUR_LIMIT = 1_000_000;

export const RunComparisonRequestSchema = z
  .object({
    series_representation: z.literal(LIVE_SERIES_REPRESENTATION),
    expected_revisions: z
      .array(z.object({ run_id: UuidSchema, expected_data_revision: DataRevisionSchema }))
      .nullish(),
    expected_catalog_fingerprint: z
      .string()
      .regex(/^[0-9a-f]{64}$/)
      .nullish(),
    group_by: ComparisonGroupSchema.optional(),
    include_members: z.boolean().optional(),
    run_ids: z.array(UuidSchema).min(1),
    metrics: z.array(z.string().trim().min(1)).min(1).nullable().optional(),
    alignment: RunComparisonAlignmentModeSchema.optional(),
    max_points_per_series: z.number().int().min(10).max(10000).optional(),
    quality: z.array(QualitySchema).min(1).nullable().optional(),
    event_anchor_kind: EventKindCodeSchema.nullish(),
    occurrence: EventOccurrenceSchema.nullish(),
    phase_filter: z.string().trim().min(1).nullable().optional(),
    requested_unit: z.string().trim().min(1).nullable().optional(),
    compatibility_mode: RunComparisonCompatibilityModeSchema.optional().default('warn'),
    at_times: z
      .array(
        z.object({
          metric_code: z
            .string()
            .regex(/^\P{Cc}+$/u)
            .trim()
            .min(1),
          requested_hours: z.number().min(-COMPARISON_HOUR_LIMIT).max(COMPARISON_HOUR_LIMIT),
        })
      )
      .max(MAX_COMPARISON_AT_TIMES)
      .optional(),
  })
  .superRefine(({ group_by = 'run', run_ids }, context) => {
    if (run_ids.length <= comparisonRunLimit(group_by)) return;
    if (group_by === 'treatment') {
      context.addIssue({
        code: 'custom',
        path: ['run_ids'],
        message: TREATMENT_COMPARISON_LIMIT_MESSAGE,
      });
    } else {
      context.addIssue({
        code: 'too_big',
        origin: 'array',
        maximum: MAX_COMPARISON_RUNS,
        inclusive: true,
        path: ['run_ids'],
      });
    }
  });

export type RunUpdate = z.input<typeof RunUpdateSchema>;
export type RunComparisonAlignmentMode = z.infer<typeof RunComparisonAlignmentModeSchema>;
export type RunComparisonRequest = z.input<typeof RunComparisonRequestSchema>;
export type ParsedRunComparisonRequest = z.infer<typeof RunComparisonRequestSchema>;
