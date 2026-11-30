import { z } from 'zod';
import { TITLE_MAX } from './artifacts.schema';
import { UuidSchema } from './common.schema';
import { SELECTION_MAX_RUNS, SERIES_RUN_LIMIT } from './scientific-queries.schema';

/**
 * A template is code-owned and
 * carries no concrete run, study or response identity; every identity is a bound slot.
 */
const NARRATIVE_TEXT_MAX = 2000;

export const TemplateBindingsSchema = z
  .object({
    run_ids: z.array(UuidSchema).min(1).max(SERIES_RUN_LIMIT).nullable().default(null),
    acquisition_ids: z.array(UuidSchema).min(1).max(SELECTION_MAX_RUNS).nullable().default(null),
    metric_id: UuidSchema.nullable().default(null),
    experiment_id: UuidSchema.nullable().default(null),
    response_id: UuidSchema.nullable().default(null),
    title: z.string().min(1).max(TITLE_MAX).nullable().default(null),
    narrative: z.string().min(1).max(NARRATIVE_TEXT_MAX).nullable().default(null),
  })
  .strict();

export type TemplateBindings = z.infer<typeof TemplateBindingsSchema>;
