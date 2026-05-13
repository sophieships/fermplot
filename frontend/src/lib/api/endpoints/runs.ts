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
  type RunListResponse,
  RunListResponseSchema,
} from '@/lib/validation/runs.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';

export type { RunComparisonRequest, RunComparisonResponse } from '@/lib/validation/runs.schema';

export interface RunsListParams {
  experiment_id?: string;
  status?: string;
  limit?: number;
  offset?: number;
}

export interface RunDataParams {
  max_points?: number;
  quality?: string;
}

export const runsAPI = {
  list: (params?: RunsListParams) =>
    apiClient.get<RunListResponse>('/runs', {
      params: params as Record<string, string | number | boolean>,
      schema: RunListResponseSchema,
    }),

  compare: async (request: RunComparisonRequest) => {
    let body: ParsedRunComparisonRequest;
    try {
      body = RunComparisonRequestSchema.parse(request);
    } catch (error) {
      throw new ValidationError('Request validation failed', error);
    }
    return apiClient.post<RunComparisonResponse>('/runs/compare', body, {
      schema: RunComparisonResponseSchema,
    });
  },

  get: (runId: string) =>
    apiClient.get<RunDetail>(`/runs/${encodeURIComponent(runId)}`, {
      schema: RunDetailSchema,
    }),

  getData: (runId: string, params?: RunDataParams) =>
    apiClient.get<RunDataResponse>(`/runs/${encodeURIComponent(runId)}/data`, {
      params: params as Record<string, string | number | boolean>,
      schema: RunDataResponseSchema,
    }),

  getEvents: (runId: string) =>
    apiClient.get<RunEventsResponse>(`/runs/${encodeURIComponent(runId)}/events`, {
      schema: RunEventsResponseSchema,
    }),
};
