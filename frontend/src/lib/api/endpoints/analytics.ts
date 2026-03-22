// ⚠️ PLACEHOLDER — NOT BACKED BY PRODUCTION API. Do not extend without implementing the backend first.
// Intentionally excluded from frontend/src/lib/api/index.ts.
import { z } from 'zod';
import { apiClient } from '../client';

const TimeSeriesDataPointSchema = z.object({
  timestamp: z.string().datetime(),
  value: z.number(),
  label: z.string().optional(),
});

const TimeSeriesDataSchema = z.object({
  batchId: z.string(),
  series: z.array(TimeSeriesDataPointSchema),
  unit: z.string(),
  parameter: z.string(),
});

const SummaryMetricsSchema = z.object({
  totalBatches: z.number(),
  activeBatches: z.number(),
  averageYield: z.number(),
  successRate: z.number(),
  totalProduction: z.number(),
  averageDuration: z.string(),
});

const RecentActivitySchema = z.object({
  id: z.string(),
  timestamp: z.string().datetime(),
  action: z.string(),
  user: z.object({
    id: z.string(),
    name: z.string(),
  }),
  details: z.string(),
  batchId: z.string().optional(),
});

const ComparisonDataSchema = z.object({
  batches: z.array(
    z.object({
      id: z.string(),
      name: z.string(),
      metrics: z.record(z.string(), z.number()),
    })
  ),
  parameters: z.array(z.string()),
});

export type TimeSeriesData = z.infer<typeof TimeSeriesDataSchema>;
export type SummaryMetrics = z.infer<typeof SummaryMetricsSchema>;
export type RecentActivity = z.infer<typeof RecentActivitySchema>;
export type ComparisonData = z.infer<typeof ComparisonDataSchema>;

export const analyticsAPI = {
  getSummaryMetrics: (dateRange?: { start: string; end: string }) =>
    apiClient.get<SummaryMetrics>('/analytics/summary', {
      params: dateRange,
      schema: SummaryMetricsSchema,
    }),

  getTimeSeries: (params: {
    batchId: string;
    parameter: 'yield' | 'cellDensity' | 'temperature' | 'pH' | 'dissolvedOxygen';
    dateRange?: { start: string; end: string };
    resolution?: 'minute' | 'hour' | 'day';
  }) =>
    apiClient.get<TimeSeriesData>('/analytics/timeseries', {
      params: {
        batchId: params.batchId,
        parameter: params.parameter,
        ...(params.dateRange && {
          startDate: params.dateRange.start,
          endDate: params.dateRange.end,
        }),
        ...(params.resolution && { resolution: params.resolution }),
      },
      schema: TimeSeriesDataSchema,
    }),

  getMultipleTimeSeries: (params: {
    batchIds: string[];
    parameters: string[];
    dateRange?: { start: string; end: string };
  }) =>
    apiClient.post<TimeSeriesData[]>('/analytics/timeseries/multiple', params, {
      schema: z.array(TimeSeriesDataSchema),
    }),

  getRecentActivity: (limit: number = 10) =>
    apiClient.get<RecentActivity[]>('/analytics/activity', {
      params: { limit },
      schema: z.array(RecentActivitySchema),
    }),

  getBatchComparison: (batchIds: string[]) =>
    apiClient.post<ComparisonData>(
      '/analytics/compare',
      { batchIds },
      {
        schema: ComparisonDataSchema,
      }
    ),

  getTrendAnalysis: (params: {
    parameter: string;
    dateRange: { start: string; end: string };
    groupBy: 'day' | 'week' | 'month';
  }) =>
    apiClient.get<{
      trend: 'increasing' | 'decreasing' | 'stable';
      changePercent: number;
      dataPoints: Array<{ date: string; value: number }>;
    }>('/analytics/trends', {
      params: {
        parameter: params.parameter,
        startDate: params.dateRange.start,
        endDate: params.dateRange.end,
        groupBy: params.groupBy,
      },
    }),

  getCorrelations: (params: { batchId: string; parameters: string[] }) =>
    apiClient.get<{
      correlations: Array<{
        param1: string;
        param2: string;
        coefficient: number;
        pValue: number;
      }>;
    }>('/analytics/correlations', {
      params: {
        batchId: params.batchId,
        parameters: params.parameters.join(','),
      },
    }),

  exportReport: (params: {
    batchIds?: string[];
    dateRange: { start: string; end: string };
    metrics: string[];
    format: 'pdf' | 'excel';
  }) =>
    apiClient.post<Blob>('/analytics/export', params, {
      headers: {
        Accept:
          params.format === 'pdf'
            ? 'application/pdf'
            : 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      },
    }),

  getPredictions: (batchId: string) =>
    apiClient.get<{
      estimatedCompletion: string;
      predictedYield: number;
      confidence: number;
      recommendations: string[];
    }>(`/analytics/predictions/${batchId}`),
};
