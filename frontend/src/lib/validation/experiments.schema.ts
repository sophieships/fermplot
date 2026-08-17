import { z } from 'zod';
import { UuidSchema } from './common.schema';

/**
 * An experiment as the read API serves it, list item and detail alike: both routes
 * return the same record (`backend/app/schemas/experiments.py`).
 *
 * `status` stays an open string rather than an enum of the two documented values.
 * `experiments.status` is a plain varchar, so a row written outside this API can carry
 * a third value — and a Zod enum would turn that row into a failed read of the whole
 * page instead of a name this UI can still display.
 */
export const ExperimentSchema = z.object({
  id: UuidSchema,
  name: z.string().min(1),
  description: z.string().nullable().optional(),
  status: z.string().min(1),
  run_count: z.number().int().nonnegative(),
  created_at: z.string(),
  updated_at: z.string(),
});

export const ExperimentListResponseSchema = z.object({
  experiments: z.array(ExperimentSchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
});

export type Experiment = z.infer<typeof ExperimentSchema>;
export type ExperimentListResponse = z.infer<typeof ExperimentListResponseSchema>;
