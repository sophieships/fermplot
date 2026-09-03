import { z } from 'zod';
import { UuidSchema } from './common.schema';

/**
 * `status` is an open string and `name` has no `min(1)`: neither column has a CHECK, and a
 * Zod enum or `min(1)` would fail the whole list on one row written outside this API.
 */
export const ExperimentSchema = z.object({
  id: UuidSchema,
  name: z.string(),
  description: z.string().nullable().optional(),
  status: z.string().min(1),
  run_count: z.number().int().nonnegative(),
  created_at: z.string(),
  updated_at: z.string(),
});

/** Narrower than a record's `status`: the server declares this filter a `Literal` and 422s anything else. */
export const ExperimentStatusFilterSchema = z.enum(['active', 'archived']);

export const ExperimentListResponseSchema = z.object({
  experiments: z.array(ExperimentSchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
});

export type Experiment = z.infer<typeof ExperimentSchema>;
export type ExperimentStatusFilter = z.infer<typeof ExperimentStatusFilterSchema>;
export type ExperimentListResponse = z.infer<typeof ExperimentListResponseSchema>;
