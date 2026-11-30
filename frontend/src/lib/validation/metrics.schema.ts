import { z } from 'zod';
import { UuidSchema } from './common.schema';

// Backend classification, not the UI grouping (`runs/types/index.ts` MeasurementCategory).
export const MeasurementCategorySchema = z.enum([
  'process_variable',
  'offline_assay',
  'calculated',
  'derived',
]);

const QuantityKindSchema = z.enum([
  'concentration',
  'amount_in_vessel',
  'cumulative_amount_delivered',
  'cumulative_amount_removed',
  'cumulative_net_gas_exchange',
  'inlet_gas_fraction',
  'outlet_gas_fraction',
  'volumetric_consumption_rate',
  'volumetric_evolution_rate',
  'vessel_consumption_rate',
  'vessel_evolution_rate',
  'optical_density',
  'volume',
  'cumulative_volume_withdrawn',
  'vessel_mass',
  'bottle_mass',
  'density',
  'cumulative_mass_delivered',
  'cumulative_volume_delivered',
]);

const SubMetricSchema = z.object({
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
  quantity_kind: QuantityKindSchema.nullable().optional(),
  species: z.string().nullable().optional(),
  reported_as: z.string().nullable().optional(),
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

const MetricListItemSchema = MetricSchema.pick({
  id: true,
  code: true,
  display_name: true,
  measurement_category: true,
  default_unit_id: true,
  quantity_kind: true,
  species: true,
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

export type MeasurementCategory = z.infer<typeof MeasurementCategorySchema>;
export type QuantityKind = z.infer<typeof QuantityKindSchema>;
export type SubMetric = z.infer<typeof SubMetricSchema>;
export type Metric = z.infer<typeof MetricSchema>;
export type MetricListItem = z.infer<typeof MetricListItemSchema>;
export type MetricListResponse = z.infer<typeof MetricListResponseSchema>;
