import {
  type AnalysisRunCreate,
  AnalysisRunCreateSchema,
  type AnalysisRunListResponse,
  AnalysisRunListResponseSchema,
  type AnalysisRunRead,
  AnalysisRunReadSchema,
  type DerivedMetricListResponse,
  DerivedMetricListResponseSchema,
  type DerivedMetricRecomputeRequest,
  DerivedMetricRecomputeRequestSchema,
  type DerivedMetricRecomputeResponse,
  DerivedMetricRecomputeResponseSchema,
} from '@/lib/validation/analysis.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import type { RequestConfig } from '../types';

function parseRequest<T>(schema: { parse: (value: unknown) => T }, data: unknown): T {
  try {
    return schema.parse(data);
  } catch (error) {
    throw new ValidationError('Request validation failed', error);
  }
}

export interface AnalysisRunsListParams {
  file_id?: string;
  run_id?: string;
  limit?: number;
  offset?: number;
}

export interface DerivedMetricsParams {
  /** Comma-separated quality values, as the endpoint's `quality` vocabulary spells them. */
  quality?: string;
}

export const analysisAPI = {
  create: (data: AnalysisRunCreate, config: RequestConfig = {}) =>
    apiClient.post<AnalysisRunRead>('/analysis-runs', parseRequest(AnalysisRunCreateSchema, data), {
      ...config,
      schema: AnalysisRunReadSchema,
    }),

  list: (params?: AnalysisRunsListParams, config: RequestConfig = {}) =>
    apiClient.get<AnalysisRunListResponse>('/analysis-runs', {
      ...config,
      params: params ? { ...params } : undefined,
      schema: AnalysisRunListResponseSchema,
    }),

  get: (analysisRunId: string, config: RequestConfig = {}) =>
    apiClient.get<AnalysisRunRead>(`/analysis-runs/${encodeURIComponent(analysisRunId)}`, {
      ...config,
      schema: AnalysisRunReadSchema,
    }),

  derivedMetrics: (runId: string, params?: DerivedMetricsParams, config: RequestConfig = {}) =>
    apiClient.get<DerivedMetricListResponse>(`/runs/${encodeURIComponent(runId)}/derived-metrics`, {
      ...config,
      params: params ? { ...params } : undefined,
      schema: DerivedMetricListResponseSchema,
    }),

  recompute: (
    runId: string,
    data: DerivedMetricRecomputeRequest = {},
    config: RequestConfig = {}
  ) =>
    apiClient.post<DerivedMetricRecomputeResponse>(
      `/runs/${encodeURIComponent(runId)}/derived-metrics/recompute`,
      parseRequest(DerivedMetricRecomputeRequestSchema, data),
      { ...config, schema: DerivedMetricRecomputeResponseSchema }
    ),
};
