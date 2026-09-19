import { z } from 'zod';
import { QualitySchema, UuidSchema } from './common.schema';
import { matrixControlFields, refineMatrixControls } from './prepared-study.schema';
import { SeriesRepresentationSchema } from './series.schema';

/**
 * Mirrors the closed request models in `backend/app/schemas/scientific_queries.py`. An
 * artifact definition embeds one of these verbatim, so the client must refuse a selection
 * the server would refuse rather than send it and read the 422 back.
 */
export const SELECTION_MAX_RUNS = 512;
export const SELECTION_MAX_METRICS = 64;
export const SELECTION_MAX_RESPONSES = 64;
export const SERIES_MIN_POINT_BUDGET = 4;
export const SERIES_MAX_POINT_BUDGET = 2_000;
export const SERIES_DEFAULT_POINT_BUDGET = 1_000;
export const SERIES_RUN_LIMIT = 12;
export const SERIES_METRIC_LIMIT = 8;
export const PREPARED_PAGE_DEFAULT = 50;
export const PREPARED_PAGE_MAX = 200;

const unique = <T>(values: readonly T[] | null | undefined) =>
  values === null || values === undefined || new Set(values).size === values.length;

export const SeriesQuerySchema = z
  .object({
    kind: z.literal('series'),
    series_representation: SeriesRepresentationSchema,
    run_ids: z.array(UuidSchema).min(1).max(SELECTION_MAX_RUNS),
    metric_ids: z.array(UuidSchema).max(SELECTION_MAX_METRICS).nullable().default(null),
    acquisition_ids: z.array(UuidSchema).max(SELECTION_MAX_RUNS).nullable().default(null),
    alignment: z.enum(['relative', 'absolute']).default('relative'),
    event_anchor: z.string().min(1).max(120).nullable().default(null),
    phase_filter: z.string().min(1).max(120).nullable().default(null),
    start_hours: z.number().finite().nullable().default(null),
    end_hours: z.number().finite().nullable().default(null),
    quality: z.array(QualitySchema).min(1).nullable().default(null),
    point_budget: z
      .number()
      .int()
      .min(SERIES_MIN_POINT_BUDGET)
      .max(SERIES_MAX_POINT_BUDGET)
      .default(SERIES_DEFAULT_POINT_BUDGET),
    include_events: z.boolean().default(false),
    include_phases: z.boolean().default(false),
  })
  .strict()
  .superRefine((query, ctx) => {
    for (const field of ['run_ids', 'metric_ids', 'acquisition_ids', 'quality'] as const) {
      if (!unique(query[field])) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: [field],
          message: 'Selection identities must be unique',
        });
      }
    }
    if (
      query.start_hours !== null &&
      query.end_hours !== null &&
      query.start_hours > query.end_hours
    ) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['start_hours'],
        message: 'start_hours must be less than or equal to end_hours',
      });
    }
  });

const preparedFields = {
  experiment_id: UuidSchema,
  response_ids: z.array(UuidSchema).min(1).max(SELECTION_MAX_RESPONSES).nullable().default(null),
  run_ids: z.array(UuidSchema).min(1).max(SELECTION_MAX_RUNS).nullable().default(null),
  reference_run_ids: z.array(UuidSchema).max(SELECTION_MAX_RESPONSES).default([]),
  limit: z.number().int().min(1).max(PREPARED_PAGE_MAX).default(PREPARED_PAGE_DEFAULT),
  offset: z.number().int().nonnegative().default(0),
};

function refinePrepared(
  query: { run_ids: string[] | null; reference_run_ids: string[]; response_ids: string[] | null },
  ctx: z.RefinementCtx
) {
  for (const field of ['run_ids', 'reference_run_ids', 'response_ids'] as const) {
    if (!unique(query[field])) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: [field],
        message: 'Selection identities must be unique',
      });
    }
  }
}

export const TableQuerySchema = z
  .object({
    ...preparedFields,
    kind: z.literal('table'),
    ...matrixControlFields,
    sort_response_id: UuidSchema.nullable().default(null),
    direction: z.enum(['asc', 'desc']).default('asc'),
  })
  .strict()
  .superRefine((query, ctx) => {
    refinePrepared(query, ctx);
    refineMatrixControls(query, ctx);
  });

export type SeriesQuery = z.infer<typeof SeriesQuerySchema>;
export type TableQuery = z.infer<typeof TableQuerySchema>;
