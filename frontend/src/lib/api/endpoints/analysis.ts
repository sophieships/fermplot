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

// The client retries a failed request up to `times` attempts by default, including on
// timeout — and it does so regardless of method (`client.ts:234-246`). Both writes below append
// rows on every attempt (an analysis run, its results, derived metric versions, an audit
// event), and a recompute re-runs the whole analysis stack over the run, so exceeding the 30 s
// default timeout is realistic on a large run. One attempt only: a duplicated recompute is
// worse than a reported timeout.
const SINGLE_ATTEMPT: RequestConfig['retry'] = { times: 1 };

export interface AnalysisRunsListParams {
  file_id?: string;
  run_id?: string;
  limit?: number;
  offset?: number;
}

export interface DerivedMetricsParams {
  /** Comma-separated quality values; build it with `qualityParam`. */
  quality?: string;
}

export const analysisAPI = {
  create: (data: AnalysisRunCreate, config: RequestConfig = {}) =>
    apiClient.post<AnalysisRunRead>('/analysis-runs', parseRequest(AnalysisRunCreateSchema, data), {
      retry: SINGLE_ATTEMPT,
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
      { retry: SINGLE_ATTEMPT, ...config, schema: DerivedMetricRecomputeResponseSchema }
    ),
};
