import { z } from 'zod';

// The API buckets by UTC calendar day and serialises the bucket as a bare date, so the
// chart can label a bar without re-deriving which day a timestamp belongs to.
const UtcDaySchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, 'expected a YYYY-MM-DD UTC day');

export const ActivityDaySchema = z.object({
  day: UtcDaySchema,
  runs: z.number().int().nonnegative(),
  ingestions: z.number().int().nonnegative(),
});

export const ActivityResponseSchema = z.object({
  // The window the server actually aggregated, echoed back with both bounds resolved.
  since: z.string(),
  until: z.string(),
  // Dense and zero-filled: one row per UTC day between the bounds, inclusive.
  days: z.array(ActivityDaySchema),
});

export type ActivityDay = z.infer<typeof ActivityDaySchema>;
export type ActivityResponse = z.infer<typeof ActivityResponseSchema>;
