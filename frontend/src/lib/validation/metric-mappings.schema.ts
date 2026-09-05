import { z } from 'zod';
import { UuidSchema } from './common.schema';

export const MappingResolutionMethodSchema = z.enum([
  'exact',
  'fuzzy',
  'auto_created',
  'manual',
  'fallback',
  'unresolved',
]);

export const MappingUnitResolutionSchema = z.enum([
  'absent',
  'absent_default',
  'resolved',
  'explicit_unresolved',
]);

export const MappingConfirmationStateSchema = z.enum(['all', 'confirmed', 'unconfirmed']);

export const MetricMappingMetricSummarySchema = z.object({
  id: UuidSchema,
  code: z.string().min(1),
  display_name: z.string().min(1),
  version: z.number().int().positive(),
  is_reviewed: z.boolean(),
});

export const MetricMappingUnitSummarySchema = z.object({
  id: UuidSchema,
  symbol: z.string().min(1),
  name: z.string().min(1),
  unit_type: z.string().min(1),
});

export const MetricMappingCandidateSchema = z.object({
  code: z.string().min(1),
  measurement_type_id: UuidSchema.nullable().optional(),
  display_name: z.string().nullable().optional(),
  is_reviewed: z.boolean().nullable().optional(),
});

export const MetricMappingDataSourceSummarySchema = z.object({
  id: UuidSchema,
  run_id: UuidSchema,
  source_type: z.string().min(1),
  source_name: z.string().nullable().optional(),
  uploaded_file_id: UuidSchema.nullable().optional(),
  uploaded_filename: z.string().nullable().optional(),
  checksum: z.string().nullable().optional(),
  ingested_at: z.string().nullable().optional(),
});

export const MetricMappingSampleValueSchema = z.object({
  row_index: z.number().int().nonnegative(),
  time_hours: z.number().nullable().optional(),
  value_raw: z.string().nullable().optional(),
  value_numeric: z.number().nullable().optional(),
  unit_raw: z.string().nullable().optional(),
});

export const MetricMappingSourceContextSchema = z.object({
  raw_count: z.number().int().nonnegative(),
  unit_raw_values: z.array(z.string()),
  time_hours_min: z.number().nullable().optional(),
  time_hours_max: z.number().nullable().optional(),
  value_numeric_min: z.number().nullable().optional(),
  value_numeric_max: z.number().nullable().optional(),
  sample_values: z.array(MetricMappingSampleValueSchema),
});

export const MetricMappingSchema = z.object({
  id: UuidSchema,
  data_source_id: UuidSchema,
  run_id: UuidSchema,
  original_column: z.string().min(1),
  current_metric: MetricMappingMetricSummarySchema.nullable(),
  unit: MetricMappingUnitSummarySchema.nullable().optional(),
  unit_resolution: MappingUnitResolutionSchema,
  unit_symbol_raw: z.string().nullable(),
  resolution_method: MappingResolutionMethodSchema,
  confidence: z.number().min(0).max(100),
  candidates: z.array(MetricMappingCandidateSchema),
  is_confirmed: z.boolean(),
  data_source: MetricMappingDataSourceSummarySchema,
  source_data_context: MetricMappingSourceContextSchema,
  created_at: z.string(),
  updated_at: z.string(),
});

export const MetricMappingListResponseSchema = z.object({
  mappings: z.array(MetricMappingSchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
  has_more: z.boolean(),
});

export type MappingConfirmationState = z.infer<typeof MappingConfirmationStateSchema>;
export type MappingResolutionMethod = z.infer<typeof MappingResolutionMethodSchema>;
export type MetricMapping = z.infer<typeof MetricMappingSchema>;
export type MetricMappingListResponse = z.infer<typeof MetricMappingListResponseSchema>;
