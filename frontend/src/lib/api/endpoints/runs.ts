import {
  type ParsedRunComparisonRequest,
  type RunComparisonRequest,
  RunComparisonRequestSchema,
  type RunComparisonResponse,
  RunComparisonResponseSchema,
  type RunDataResponse,
  RunDataResponseSchema,
  type RunDetail,
  RunDetailSchema,
  type RunEventsResponse,
  RunEventsResponseSchema,
  type RunFacetsResponse,
  RunFacetsResponseSchema,
  type RunListResponse,
  RunListResponseSchema,
} from '@/lib/validation/runs.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import type { RequestConfig } from '../types';

export type { RunComparisonRequest, RunComparisonResponse } from '@/lib/validation/runs.schema';

export interface RunsListParams {
  experiment_id?: string;
  status?: string;
  search?: string;
  program?: string;
  site?: string;
  scale_l_min?: number;
  scale_l_max?: number;
  organism?: string;
  product?: string;
  model_key?: string;
  operation_mode?: string;
  anomaly_profile?: string;
  campaign?: string;
  seed?: number;
  tag?: readonly string[];
  limit?: number;
  offset?: number;
}

export interface RunDataParams {
  max_points?: number;
  quality?: string;
}

export const runsAPI = {
  list: (params?: RunsListParams, config: RequestConfig = {}) =>
    apiClient.get<RunListResponse>('/runs', {
      ...config,
      params: params ? { ...params } : undefined,
      schema: RunListResponseSchema,
    }),

  facets: (params?: Omit<RunsListParams, 'limit' | 'offset'>, config: RequestConfig = {}) =>
    apiClient.get<RunFacetsResponse>('/runs/facets', {
      ...config,
      params: params ? { ...params } : undefined,
      schema: RunFacetsResponseSchema,
    }),

  compare: async (request: RunComparisonRequest, config: RequestConfig = {}) => {
    let body: ParsedRunComparisonRequest;
    try {
      body = RunComparisonRequestSchema.parse(request);
    } catch (error) {
      throw new ValidationError('Request validation failed', error);
    }
    return apiClient.post<RunComparisonResponse>('/runs/compare', body, {
      ...config,
      schema: RunComparisonResponseSchema,
    });
  },

  get: (runId: string, config: RequestConfig = {}) =>
    apiClient.get<RunDetail>(`/runs/${encodeURIComponent(runId)}`, {
      ...config,
      schema: RunDetailSchema,
    }),

  getData: (runId: string, params?: RunDataParams, config: RequestConfig = {}) =>
    apiClient.get<RunDataResponse>(`/runs/${encodeURIComponent(runId)}/data`, {
      ...config,
      params: params ? { ...params } : undefined,
      schema: RunDataResponseSchema,
    }),

  getEvents: (runId: string, config: RequestConfig = {}) =>
    apiClient.get<RunEventsResponse>(`/runs/${encodeURIComponent(runId)}/events`, {
      ...config,
      schema: RunEventsResponseSchema,
    }),
};
