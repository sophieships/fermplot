import { z } from 'zod';
import { UuidSchema } from './common.schema';

/**
 * A unit of measure from the global reference (`GET /api/units`).
 *
 * Only the fields a reader needs: the symbol a header prints and the id a metric points
 * at. Conversion metadata is the backend's business — nothing on the client converts.
 */
export const UnitSummarySchema = z.object({
  id: UuidSchema,
  symbol: z.string().min(1),
  name: z.string().min(1),
  unit_type: z.string().min(1),
});

export const UnitListResponseSchema = z.array(UnitSummarySchema);

export type UnitSummary = z.infer<typeof UnitSummarySchema>;
export type UnitListResponse = z.infer<typeof UnitListResponseSchema>;
