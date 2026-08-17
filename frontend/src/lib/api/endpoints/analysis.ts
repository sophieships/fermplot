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

// The client retries a failed request up to three attempts by default — on a 5xx, a 429, a
// network error or a timeout — regardless of method (`client.ts:234-246`). Every attempt at
// these two writes appends rows: `create` an analysis run and its results, `recompute` those
// plus a derived metric version per result and an audit event. Both run the whole analysis
// stack over the run, so passing the 30 s default timeout is realistic on a large one, and a
// recompute materializes on top of that. One attempt only, and applied after the caller's
// config so it cannot be widened by accident: a duplicated recompute is worse than a reported
// timeout.
const SINGLE_ATTEMPT: RequestConfig['retry'] = { times: 1 };

export interface AnalysisRunsListParams {
  // No `file_id`: the endpoint still filters by it, but #472 retired file-scoped analysis in
  // the UI, so nothing here builds that request.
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
      ...config,
      retry: SINGLE_ATTEMPT,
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
      { ...config, retry: SINGLE_ATTEMPT, schema: DerivedMetricRecomputeResponseSchema }
    ),
};
