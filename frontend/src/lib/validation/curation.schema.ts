import { z } from 'zod';
import {
  CountSchema,
  changeReasonPayloadShape,
  UuidSchema,
  validateRequiredChangeReason,
} from './common.schema';

export const PointAddressSchema = z.object({
  data_source_id: UuidSchema,
  column_name: z.string().min(1),
  row_index: CountSchema,
});

const selectionFields = {
  points: z.array(PointAddressSchema).min(1),
  reason: z.string().trim().min(1),
  selection_query: z.record(z.string(), z.unknown()).optional(),
  ...changeReasonPayloadShape,
};

export const MeasurementSelectionRequestSchema = z
  .object(selectionFields)
  .superRefine(validateRequiredChangeReason);

export const DeviationNoteRequestSchema = z
  .object({
    ...selectionFields,
    note: z.string().trim().min(1),
    reason: z.string().trim().min(1).optional(),
  })
  .superRefine(validateRequiredChangeReason);

export const EditValueRequestSchema = z
  .object({
    point: PointAddressSchema,
    measurement_type_id: UuidSchema,
    unit: z.string().nullable(),
    reason: z.string().trim().min(1),
    value_numeric: z.number().finite(),
    ...changeReasonPayloadShape,
  })
  .superRefine(validateRequiredChangeReason);

export const ReverseActionRequestSchema = z
  .object({
    reason: z.string().trim().min(1),
    ...changeReasonPayloadShape,
  })
  .superRefine(validateRequiredChangeReason);

export type PointAddress = z.infer<typeof PointAddressSchema>;

export function pointAddressKey(point: PointAddress): string {
  return JSON.stringify([point.data_source_id, point.column_name, point.row_index]);
}

export type MeasurementSelectionRequest = z.input<typeof MeasurementSelectionRequestSchema>;
export type DeviationNoteRequest = z.input<typeof DeviationNoteRequestSchema>;
export type EditValueRequest = z.input<typeof EditValueRequestSchema>;
export type ReverseActionRequest = z.input<typeof ReverseActionRequestSchema>;
