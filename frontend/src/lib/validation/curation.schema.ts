import { z } from 'zod';
import { CountSchema, UuidSchema } from './common.schema';

export const PointAddressSchema = z.object({
  data_source_id: UuidSchema,
  column_name: z.string().min(1),
  row_index: CountSchema,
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

export type PointAddress = z.infer<typeof PointAddressSchema>;

export function pointAddressKey(point: PointAddress): string {
  return JSON.stringify([point.data_source_id, point.column_name, point.row_index]);
}

export type MeasurementSelectionRequest = z.infer<typeof MeasurementSelectionRequestSchema>;
export type DeviationNoteRequest = z.infer<typeof DeviationNoteRequestSchema>;
export type EditValueRequest = z.infer<typeof EditValueRequestSchema>;
export type ReverseActionRequest = z.infer<typeof ReverseActionRequestSchema>;
