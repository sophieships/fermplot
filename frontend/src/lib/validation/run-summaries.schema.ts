import { z } from 'zod';

/**
 * `last` is the value at the largest curated time, not the largest value. It is null when more
 * than one usable reading shares that time; `tie_count` says how many.
 */
export const RunSummaryAggregationSchema = z.enum(['last', 'mean', 'min', 'max']);

export type RunSummaryAggregation = z.infer<typeof RunSummaryAggregationSchema>;
