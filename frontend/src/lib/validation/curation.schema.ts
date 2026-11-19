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

const CurationReplayOutcomeSchema = z.object({
  data_source_id: UuidSchema,
  outcome: z.enum(['replayed', 'orphaned']),
  orphan_reason: z
    .enum([
      'target_missing',
      'identity_rejected',
      'after_state_names_no_cell',
      'after_state_incomplete',
      'channel_changed',
    ])
    .nullable(),
});

export const CurationActionSchema = z.object({
  id: UuidSchema,
  action_type: CurationActionTypeSchema,
  status: CurationActionStatusSchema,
  replay_outcomes: z.array(CurationReplayOutcomeSchema),
  actor: z.string().min(1),
  reason: z.string().nullable().optional(),
  note: z.string().nullable().optional(),
  affected_count: CountSchema,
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

const PointAddressSchema = z.object({
  data_source_id: UuidSchema,
  column_name: z.string().min(1),
  row_index: CountSchema,
});

const StoredPointSchema = PointAddressSchema.extend({
  measurement_type_id: UuidSchema,
  unit: z.string().nullable().optional(),
  time_hours: z.number(),
  value_numeric: z.number().nullable().optional(),
  curated_value_numeric: z.number().nullable().optional(),
  curated_quality: QualitySchema,
});

export const StoredPointsResponseSchema = z.object({
  measurements: z.array(StoredPointSchema),
});

export const MeasurementSelectionRequestSchema = z.object({
  points: z.array(PointAddressSchema).min(1),
  reason: z.string().trim().min(1),
  selection_query: z.record(z.string(), z.unknown()).optional(),
});

export const DeviationNoteRequestSchema = MeasurementSelectionRequestSchema.extend({
  note: z.string().trim().min(1),
  reason: z.string().trim().min(1).optional(),
});

export const EditValueRequestSchema = z.object({
  point: PointAddressSchema,
  measurement_type_id: UuidSchema,
  unit: z.string().nullable(),
  reason: z.string().trim().min(1),
  value_numeric: z.number().finite(),
});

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
export type PointAddress = z.infer<typeof PointAddressSchema>;
export type StoredPoint = z.infer<typeof StoredPointSchema>;
export type StoredPointsResponse = z.infer<typeof StoredPointsResponseSchema>;
export type MeasurementSelectionRequest = z.infer<typeof MeasurementSelectionRequestSchema>;
export type DeviationNoteRequest = z.infer<typeof DeviationNoteRequestSchema>;
export type EditValueRequest = z.infer<typeof EditValueRequestSchema>;
export type ReverseActionRequest = z.infer<typeof ReverseActionRequestSchema>;
