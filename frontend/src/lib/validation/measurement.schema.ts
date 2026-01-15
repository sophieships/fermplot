import { z } from 'zod';
import { DatetimeSchema, QualitySchema, UuidSchema } from './common.schema';

export const MeasurementUnitSchema = z.enum(['g/L', 'OD600', 'pH', '°C', 'rpm', 'L/min', '%']);

export const MeasurementSchema = z.object({
  id: UuidSchema,
  timestamp: DatetimeSchema,
  value: z.number().finite(),
  unit: MeasurementUnitSchema,
  quality: QualitySchema,
  sensorId: z.string().optional(),
  notes: z.string().max(500).optional(),
});

export const MeasurementArraySchema = z.array(MeasurementSchema);

export type Measurement = z.infer<typeof MeasurementSchema>;
export type MeasurementUnit = z.infer<typeof MeasurementUnitSchema>;
