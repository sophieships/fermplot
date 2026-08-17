import { z } from 'zod';
import { UuidSchema } from './common.schema';

/**
 * An experiment as the read API serves it, list item and detail alike: both routes
 * return the same record (`backend/app/schemas/experiments.py`).
 *
 * `status` stays an open string rather than an enum of the two documented values: the
 * column carries no CHECK constraint (see `backend/app/schemas/experiments.py`), so a row
 * written outside this API can hold a third value — and a Zod enum would turn that row
 * into a failed read of the whole page instead of a name this UI can still display.
 *
 * `name` is unconstrained past being a string for the same reason: the column is
 * `String(255)` NOT NULL with no non-empty check, so one seeded or hand-inserted blank
 * name would otherwise fail the whole list — every group header and the run-detail chip
 * with it. Callers fall back to an id prefix for a blank name (`experimentIdLabel`).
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

/**
 * The statuses `GET /api/experiments` accepts as a filter.
 *
 * Narrower than the `status` a record can carry, deliberately: the server declares this
 * parameter a `Literal` and 422s anything else, so a typo should fail at the call site
 * rather than on the wire.
 */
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
