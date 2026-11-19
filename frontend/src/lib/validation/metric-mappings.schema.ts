import { z } from 'zod';
import { CountSchema, UuidSchema } from './common.schema';
import { SourceProfileReferenceSchema } from './source-profiles.schema';

const MappingResolutionMethodSchema = z.enum([
  'exact',
  'fuzzy',
  'auto_created',
  'manual',
  'fallback',
  'unresolved',
  'profile',
]);

export const MappingConfirmationStateSchema = z.enum(['all', 'confirmed', 'unconfirmed']);

const MappingUnitResolutionSchema = z.enum([
  'absent',
  'absent_default',
  'resolved',
  'explicit_unresolved',
]);

const MetricMappingMetricSummarySchema = z.object({
  id: UuidSchema,
  code: z.string().min(1),
  display_name: z.string().min(1),
  version: z.number().int().positive(),
  is_reviewed: z.boolean(),
});

const MetricMappingUnitSummarySchema = z.object({
  id: UuidSchema,
  symbol: z.string().min(1),
  name: z.string().min(1),
  unit_type: z.string().min(1),
});

const MetricMappingCandidateSchema = z.object({
  code: z.string().min(1),
  measurement_type_id: UuidSchema.nullable().optional(),
  display_name: z.string().nullable().optional(),
  is_reviewed: z.boolean().nullable().optional(),
});

const MetricMappingDataSourceSummarySchema = z.object({
  id: UuidSchema,
  run_id: UuidSchema,
  source_type: z.string().min(1),
  source_name: z.string().nullable().optional(),
  uploaded_file_id: UuidSchema.nullable().optional(),
  uploaded_filename: z.string().nullable().optional(),
  checksum: z.string().nullable().optional(),
  ingested_at: z.string().nullable().optional(),
});

const MetricMappingSampleValueSchema = z.object({
  row_index: CountSchema,
  time_hours: z.number().nullable().optional(),
  value_numeric: z.number().nullable().optional(),
  unit_raw: z.string().nullable().optional(),
});

const MetricMappingSourceContextSchema = z.object({
  raw_count: CountSchema.nullable(),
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
  source_profile: SourceProfileReferenceSchema.nullable(),
  data_source: MetricMappingDataSourceSummarySchema,
  source_data_context: MetricMappingSourceContextSchema,
  created_at: z.string(),
  updated_at: z.string(),
});

export const MetricMappingListResponseSchema = z.object({
  mappings: z.array(MetricMappingSchema),
  total: CountSchema,
  limit: z.number().int().positive(),
  offset: CountSchema,
  has_more: z.boolean(),
});

export type MappingConfirmationState = z.infer<typeof MappingConfirmationStateSchema>;
export type MappingResolutionMethod = z.infer<typeof MappingResolutionMethodSchema>;
export type MetricMapping = z.infer<typeof MetricMappingSchema>;
export type MetricMappingListResponse = z.infer<typeof MetricMappingListResponseSchema>;
