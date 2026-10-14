import { z } from 'zod';

const ActivityEventSchema = z.object({
  kind: z.enum(['runs', 'analyses']),
  count: z.number().int().positive(),
  latest_at: z.string(),
  earliest_at: z.string(),
  run_id: z.string().min(1).nullable(),
  label: z.string().nullable(),
});

export const ActivityResponseSchema = z.object({
  events: z.array(ActivityEventSchema),
});

export type ActivityEvent = z.infer<typeof ActivityEventSchema>;
export type ActivityResponse = z.infer<typeof ActivityResponseSchema>;
