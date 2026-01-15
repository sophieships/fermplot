import { z } from 'zod';
import { UuidSchema } from './common.schema';

/**
 * Backend metric classification categories from database schema.
 * Used for API data validation, NOT for UI display grouping.
 * @see runs/types/index.ts MeasurementCategory for UI display categories
 */
export const MeasurementCategorySchema = z.enum([
  'process_variable',
  'offline_assay',
  'calculated',
  'derived',
]);

export const SubMetricSchema = z.object({
  code: z.string(),
  display_name: z.string(),
  priority: z.number().int().min(0),
});

export const MetricSchema = z.object({
  id: UuidSchema,
  code: z.string(),
  display_name: z.string(),
  description: z.string().nullable().optional(),
  measurement_category: MeasurementCategorySchema.nullable().optional(),
  default_unit_id: UuidSchema.nullable().optional(),
  molar_mass: z.number().nullable().optional(),
  is_timeseries: z.boolean(),
  alternative_names: z.array(z.string()),
  sub_metrics: z.array(SubMetricSchema),
  is_active: z.boolean(),
  is_reviewed: z.boolean(),
  validation_min: z.number().nullable().optional(),
  validation_max: z.number().nullable().optional(),
  created_at: z.string(),
  updated_at: z.string(),
});

export const MetricListItemSchema = MetricSchema.pick({
  id: true,
  code: true,
  display_name: true,
  measurement_category: true,
  default_unit_id: true,
  is_timeseries: true,
  is_active: true,
  is_reviewed: true,
  updated_at: true,
});

const MetricListResponseBaseSchema = z.object({
  metrics: z.array(MetricListItemSchema),
  total: z.number(),
});

function normalizeMetricListResponse(value: unknown): unknown {
  if (!value || typeof value !== 'object') return value;
  const obj = value as Record<string, unknown>;
  if (!('metrics' in obj) && 'items' in obj) {
    return { metrics: obj.items, total: obj.total };
  }
  return value;
}

export const MetricListResponseSchema = z.preprocess(
  normalizeMetricListResponse,
  MetricListResponseBaseSchema
);

const AmbiguousMetricSchema = z.object({
  selected: MetricSchema,
  candidates: z.array(MetricSchema),
});

export const MetricResolveResponseSchema = z.object({
  resolved: z.record(z.string(), MetricSchema),
  unresolved: z.array(z.string()),
  ambiguous: z.record(z.string(), AmbiguousMetricSchema),
});

export const MetricFormSchema = z
  .object({
    display_name: z.string().min(1, 'Display name is required'),
    description: z.string().max(500).optional().nullable(),
    measurement_category: MeasurementCategorySchema.optional().nullable(),
    molar_mass: z.number().min(0).optional().nullable(),
    is_timeseries: z.boolean().default(true),
    alternative_names: z.array(z.string()).default([]),
    validation_min: z.number().optional().nullable(),
    validation_max: z.number().optional().nullable(),
  })
  .refine(
    (data) =>
      data.validation_min == null ||
      data.validation_max == null ||
      data.validation_max > data.validation_min,
    { message: 'Maximum must be greater than minimum', path: ['validation_max'] }
  );

// Type exports
export type MeasurementCategory = z.infer<typeof MeasurementCategorySchema>;
export type SubMetric = z.infer<typeof SubMetricSchema>;
export type Metric = z.infer<typeof MetricSchema>;
export type MetricListItem = z.infer<typeof MetricListItemSchema>;
export type MetricListResponse = z.infer<typeof MetricListResponseSchema>;
export type MetricResolveResponse = z.infer<typeof MetricResolveResponseSchema>;
export type MetricFormData = z.infer<typeof MetricFormSchema>;
