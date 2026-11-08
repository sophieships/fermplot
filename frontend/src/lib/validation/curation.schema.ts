import { z } from 'zod';
import {
  CountSchema,
  DatetimeSchema,
  QualitySchema,
  RunDataRevisionSchema,
  UuidSchema,
} from './common.schema';

const CurationActionTypeSchema = z.enum([
  'mark_invalid',
  'mark_suspect',
  'restore_quality',
  'add_deviation_note',
  'edit_value',
  'remap_metric',
  'reverse_action',
]);

const CurationActionStatusSchema = z.enum(['applied', 'reversed', 'failed']);

export const CurationActionSchema = z.object({
  id: UuidSchema,
  action_type: CurationActionTypeSchema,
  status: CurationActionStatusSchema,
  replay_outcome: z.enum(['replayed', 'orphaned']).nullable().optional(),
  actor: z.string().min(1),
  reason: z.string().nullable().optional(),
  note: z.string().nullable().optional(),
  affected_count: CountSchema,
  affected_measurement_ids: z.array(UuidSchema),
  selection_query: z.record(z.string(), z.unknown()).nullable().optional(),
  before_state: z.record(z.string(), z.unknown()).nullable().optional(),
  after_state: z.record(z.string(), z.unknown()).nullable().optional(),
  audit_target_metadata: z.record(z.string(), z.unknown()).nullable().optional(),
  reversed_action_id: UuidSchema.nullable().optional(),
  reversed_by_action_id: UuidSchema.nullable().optional(),
  created_at: z.string().nullable().optional(),
  updated_at: z.string().nullable().optional(),
});

export const CurationActionListResponseSchema = z.object({
  run_id: UuidSchema,
  total: CountSchema,
  limit: z.number().int().positive(),
  offset: CountSchema,
  actions: z.array(CurationActionSchema),
});

const CurationMetricSchema = z.object({
  id: UuidSchema,
  label: z.string(),
  count: z.number().int().positive(),
});

export const CurationMetricListResponseSchema = z.object({
  metrics: z.array(CurationMetricSchema),
});

export const CurationMutationResponseSchema = CurationActionSchema.extend({
  run_data_revisions: z.array(RunDataRevisionSchema),
});

/** A remap or a remap reversal answers this receipt; the ingestion job it names applies it. */
const CurationJobReceiptSchema = z.object({
  receipt_id: UuidSchema,
  operation: z.enum(['curation.remap_mapping', 'curation.remap_column', 'curation.reverse']),
  idempotency_key: z.string().min(1),
  status_code: z.literal(202),
  committed_at: DatetimeSchema,
  result: z.object({ kind: z.literal('ingestion_job'), id: UuidSchema }).strict(),
});

export const CurationReverseResponseSchema = z.union([
  CurationJobReceiptSchema,
  CurationMutationResponseSchema,
]);

const NormalizedMeasurementSchema = z.object({
  id: UuidSchema,
  measurement_id: UuidSchema.nullable(),
  measurement_type_id: UuidSchema,
  variable_display_name: z.string(),
  unit: z.string().nullable().optional(),
  time_hours: z.number(),
  value_numeric: z.number().nullable().optional(),
  curated_value_numeric: z.number().nullable().optional(),
  curated_quality: QualitySchema.nullable().optional(),
});

export const NormalizedMeasurementsResponseSchema = z.object({
  measurements: z.array(NormalizedMeasurementSchema),
});

export const MeasurementSelectionRequestSchema = z.object({
  measurement_ids: z.array(UuidSchema).min(1),
  reason: z.string().trim().min(1),
  selection_query: z.record(z.string(), z.unknown()).optional(),
});

export const DeviationNoteRequestSchema = MeasurementSelectionRequestSchema.extend({
  note: z.string().trim().min(1),
  reason: z.string().trim().min(1).optional(),
});

export const EditValueRequestSchema = z
  .object({
    reason: z.string().trim().min(1),
    value_numeric: z.number().nullable().optional(),
    value_text: z.string().nullable().optional(),
    value_json: z.record(z.string(), z.unknown()).or(z.array(z.unknown())).nullable().optional(),
  })
  .refine(
    (request) =>
      [request.value_numeric, request.value_text, request.value_json].filter(
        (value) => value !== undefined && value !== null
      ).length === 1,
    { message: 'Exactly one value field must be provided' }
  );

export const ReverseActionRequestSchema = z.object({
  reason: z.string().trim().min(1),
});

export type CurationAction = z.infer<typeof CurationActionSchema>;
export type CurationMutationResponse = z.infer<typeof CurationMutationResponseSchema>;
export type CurationJobReceipt = z.infer<typeof CurationJobReceiptSchema>;
export type CurationReverseResponse = z.infer<typeof CurationReverseResponseSchema>;
export type CurationActionListResponse = z.infer<typeof CurationActionListResponseSchema>;
export type CurationMetric = z.infer<typeof CurationMetricSchema>;
export type CurationMetricListResponse = z.infer<typeof CurationMetricListResponseSchema>;
export type NormalizedMeasurement = z.infer<typeof NormalizedMeasurementSchema>;
export type NormalizedMeasurementsResponse = z.infer<typeof NormalizedMeasurementsResponseSchema>;
export type MeasurementSelectionRequest = z.infer<typeof MeasurementSelectionRequestSchema>;
export type DeviationNoteRequest = z.infer<typeof DeviationNoteRequestSchema>;
export type EditValueRequest = z.infer<typeof EditValueRequestSchema>;
export type ReverseActionRequest = z.infer<typeof ReverseActionRequestSchema>;
