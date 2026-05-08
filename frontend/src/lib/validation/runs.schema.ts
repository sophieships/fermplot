import { z } from 'zod';
import { RunStatus } from '../../features/runs/types';

export const RunSummarySchema = z.object({
  id: z.string().min(1),
  name: z.string().min(1),
  status: z.nativeEnum(RunStatus),
  timezone: z.string().min(1).nullable().optional(),
  run_start_ts_utc: z.string().nullable().optional(),
  run_end_ts_utc: z.string().nullable().optional(),
  created_at: z.string(),
  experiment_id: z.string().min(1).nullable().optional(),
});

export const RunDetailSchema = z.object({
  id: z.string().min(1),
  name: z.string().min(1),
  description: z.string().min(1).nullable().optional(),
  status: z.nativeEnum(RunStatus),
  timezone: z.string().min(1).nullable().optional(),
  run_start_ts_utc: z.string().nullable().optional(),
  run_end_ts_utc: z.string().nullable().optional(),
  run_metadata: z.record(z.string(), z.unknown()).nullable().optional(),
  experiment_id: z.string().min(1).nullable().optional(),
  created_at: z.string(),
  updated_at: z.string(),
});

export const RunListResponseSchema = z.object({
  runs: z.array(RunSummarySchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
});

export const RunDataVariableSchema = z
  .object({
    variable_name: z.string().min(1),
    variable_display_name: z.string().min(1),
    unit: z.string().min(1).nullable().optional(),
    times: z.array(z.number()),
    values: z.array(z.number().nullable()),
  })
  .superRefine((variable, ctx) => {
    if (variable.times.length !== variable.values.length) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['values'],
        message: `Length (${variable.values.length}) must match times length (${variable.times.length})`,
      });
    }
    variable.times.forEach((time, idx) => {
      const previousTime = variable.times[idx - 1];
      if (previousTime !== undefined && time < previousTime) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['times', idx],
          message: 'Times must be sorted in ascending order',
        });
      }
    });
  });

export const RunDataResponseSchema = z
  .object({
    run_id: z.string().min(1),
    run_name: z.string().min(1),
    unified_time: z.array(z.number()),
    variables: z.array(RunDataVariableSchema),
    metadata: z.record(z.string(), z.unknown()).nullable().optional(),
  })
  .superRefine((data, ctx) => {
    data.unified_time.forEach((time, idx) => {
      const previousTime = data.unified_time[idx - 1];
      if (previousTime !== undefined && time <= previousTime) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          path: ['unified_time', idx],
          message: 'unified_time must be sorted and unique',
        });
      }
    });

    const unifiedTimes = new Set(data.unified_time);
    data.variables.forEach((variable, idx) => {
      variable.times.forEach((time, timeIdx) => {
        if (!unifiedTimes.has(time)) {
          ctx.addIssue({
            code: z.ZodIssueCode.custom,
            path: ['variables', idx, 'times', timeIdx],
            message: `Time (${time}) must be present in unified_time`,
          });
        }
      });
    });
  });

export const RunEventSummarySchema = z.object({
  id: z.string().min(1),
  event_type: z.string().min(1),
  event_ts_utc: z.string().nullable().optional(),
  time_source: z.string().min(1),
  description: z.string().nullable().optional(),
  created_at: z.string(),
  created_by: z.string().min(1).nullable().optional(),
});

export const RunEventsResponseSchema = z.object({
  run_id: z.string().min(1),
  events: z.array(RunEventSummarySchema),
  total: z.number().int().nonnegative(),
});

// Type exports
export type RunSummary = z.infer<typeof RunSummarySchema>;
export type RunDetail = z.infer<typeof RunDetailSchema>;
export type RunListResponse = z.infer<typeof RunListResponseSchema>;
export type RunDataVariable = z.infer<typeof RunDataVariableSchema>;
export type RunDataResponse = z.infer<typeof RunDataResponseSchema>;
export type RunEventSummary = z.infer<typeof RunEventSummarySchema>;
export type RunEventsResponse = z.infer<typeof RunEventsResponseSchema>;
