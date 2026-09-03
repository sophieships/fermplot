import { z } from 'zod';
import { UuidSchema } from './common.schema';

export const UnitSummarySchema = z.object({
  id: UuidSchema,
  symbol: z.string().min(1),
  name: z.string().min(1),
  unit_type: z.string().min(1),
});

export const UnitListResponseSchema = z.array(UnitSummarySchema);

export type UnitSummary = z.infer<typeof UnitSummarySchema>;
export type UnitListResponse = z.infer<typeof UnitListResponseSchema>;
