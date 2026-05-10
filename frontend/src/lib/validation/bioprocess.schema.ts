import { z } from 'zod';
import { BatchIdSchema, DatetimeSchema } from './common.schema';
import { MeasurementArraySchema } from './measurement.schema';

export const BioreactorTypeSchema = z.enum([
  'stirred-tank',
  'airlift',
  'bubble-column',
  'membrane',
]);

export const ProcessPhaseSchema = z.enum([
  'batch',
  'feed',
  'inoculation',
  'growth',
  'induction',
  'production',
  'harvest',
  'complete',
]);

export const BioprocessMetadataSchema = z.object({
  organism: z.string(),
  productName: z.string(),
  targetProduct: z.string(),
  mediaType: z.string(),
  temperature: z.number().min(0).max(100),
  pH: z.number().min(0).max(14),
  dissolvedOxygen: z.number().min(0).max(100),
});

export const BioprocessBatchSchema = z.object({
  id: BatchIdSchema,
  name: z.string().min(1).max(100),
  description: z.string().max(500).optional(),
  bioreactorType: BioreactorTypeSchema,
  phase: ProcessPhaseSchema,
  startDate: DatetimeSchema,
  endDate: DatetimeSchema.optional(),
  metadata: BioprocessMetadataSchema,
  measurements: MeasurementArraySchema,
  createdAt: DatetimeSchema,
  updatedAt: DatetimeSchema,
});

export const BioprocessRowSchema = z.object({
  id: BatchIdSchema,
  name: z.string(),
  phase: ProcessPhaseSchema,
  startDate: DatetimeSchema,
  duration: z.string(),
  yield: z.number(),
  temperature: z.number(),
  pH: z.number(),
  dissolvedOxygen: z.number(),
  viability: z.number(),
  status: z.enum(['active', 'complete', 'failed']),
});

export type BioprocessBatch = z.infer<typeof BioprocessBatchSchema>;
export type BioprocessRow = z.infer<typeof BioprocessRowSchema>;
export type ProcessPhase = z.infer<typeof ProcessPhaseSchema>;
export type BioreactorType = z.infer<typeof BioreactorTypeSchema>;
export type BioprocessMetadata = z.infer<typeof BioprocessMetadataSchema>;
