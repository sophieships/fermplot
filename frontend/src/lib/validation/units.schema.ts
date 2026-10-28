import { z } from 'zod';
import { UuidSchema } from './common.schema';

const UnitSummarySchema = z.object({
  id: UuidSchema,
  symbol: z.string().min(1),
  name: z.string().min(1),
  unit_type: z.string().min(1),
  base_unit_id: UuidSchema.nullable(),
});

export const UnitListResponseSchema = z.array(UnitSummarySchema);

export type UnitListResponse = z.infer<typeof UnitListResponseSchema>;
export type UnitSummary = z.infer<typeof UnitSummarySchema>;
