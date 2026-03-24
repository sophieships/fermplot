import { z } from 'zod';
import { RunStatus } from '../../features/runs/types';

export const RunSummarySchema = z.object({
  id: z.string(),
  name: z.string(),
  status: z.nativeEnum(RunStatus),
  timezone: z.string().nullable().optional(),
  run_start_ts_utc: z.string().nullable().optional(),
  run_end_ts_utc: z.string().nullable().optional(),
  created_at: z.string(),
  experiment_id: z.string().nullable().optional(),
});

export const RunDetailSchema = z.object({
  id: z.string(),
  name: z.string(),
  description: z.string().nullable().optional(),
  status: z.nativeEnum(RunStatus),
  timezone: z.string().nullable().optional(),
  run_start_ts_utc: z.string().nullable().optional(),
  run_end_ts_utc: z.string().nullable().optional(),
  run_metadata: z.record(z.string(), z.unknown()).nullable().optional(),
  experiment_id: z.string().nullable().optional(),
  created_at: z.string(),
  updated_at: z.string(),
});

export const RunListResponseSchema = z.object({
  runs: z.array(RunSummarySchema),
  total: z.number().int().nonnegative(),
  limit: z.number().int().positive(),
  offset: z.number().int().nonnegative(),
});

export const RunDataVariableSchema = z.object({
  variable_name: z.string(),
  variable_display_name: z.string(),
  unit: z.string().nullable().optional(),
  times: z.array(z.number()),
  values: z.array(z.number().nullable()),
});

export const RunDataResponseSchema = z
  .object({
    run_id: z.string(),
    run_name: z.string(),
    unified_time: z.array(z.number()),
    variables: z.array(RunDataVariableSchema),
    metadata: z.record(z.string(), z.unknown()).nullable().optional(),
  })
  .refine(
    (data) =>
      data.variables.every((v) => v.values.length === data.unified_time.length),
    { message: 'Each variable values array must match unified_time length' }
  );

export const RunEventSummarySchema = z.object({
  id: z.string(),
  event_type: z.string(),
  event_ts_utc: z.string().nullable().optional(),
  time_source: z.string(),
  description: z.string().nullable().optional(),
  created_at: z.string(),
  created_by: z.string().nullable().optional(),
});

export const RunEventsResponseSchema = z.object({
  run_id: z.string(),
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
