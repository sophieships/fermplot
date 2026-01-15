import { z } from 'zod';
import { apiClient } from '../client';

// Analytics-specific schemas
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

// Types
export type TimeSeriesData = z.infer<typeof TimeSeriesDataSchema>;
export type SummaryMetrics = z.infer<typeof SummaryMetricsSchema>;
export type RecentActivity = z.infer<typeof RecentActivitySchema>;
export type ComparisonData = z.infer<typeof ComparisonDataSchema>;

// API endpoints
export const analyticsAPI = {
  // Get summary metrics
  getSummaryMetrics: (dateRange?: { start: string; end: string }) =>
    apiClient.get<SummaryMetrics>('/analytics/summary', {
      params: dateRange,
      schema: SummaryMetricsSchema,
    }),

  // Get time series data for a batch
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

  // Get multiple time series for comparison
  getMultipleTimeSeries: (params: {
    batchIds: string[];
    parameters: string[];
    dateRange?: { start: string; end: string };
  }) =>
    apiClient.post<TimeSeriesData[]>('/analytics/timeseries/multiple', params, {
      schema: z.array(TimeSeriesDataSchema),
    }),

  // Get recent activity
  getRecentActivity: (limit: number = 10) =>
    apiClient.get<RecentActivity[]>('/analytics/activity', {
      params: { limit },
      schema: z.array(RecentActivitySchema),
    }),

  // Get batch comparison data
  getBatchComparison: (batchIds: string[]) =>
    apiClient.post<ComparisonData>(
      '/analytics/compare',
      { batchIds },
      {
        schema: ComparisonDataSchema,
      }
    ),

  // Get trend analysis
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

  // Get correlations between parameters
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

  // Export analytics report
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

  // Get predictions based on current data
  getPredictions: (batchId: string) =>
    apiClient.get<{
      estimatedCompletion: string;
      predictedYield: number;
      confidence: number;
      recommendations: string[];
    }>(`/analytics/predictions/${batchId}`),
};
