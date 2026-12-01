import { z } from 'zod';
import { RecomputeRequestSchema } from './experiment-responses.schema';

export const RefreshRequestSchema = RecomputeRequestSchema.safeExtend({
  retry_failed: z.boolean().optional(),
});
export type RefreshRequest = z.infer<typeof RefreshRequestSchema>;
