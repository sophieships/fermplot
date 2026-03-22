import {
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

export interface RunsListParams {
  experiment_id?: string;
  status?: string;
  limit?: number;
  offset?: number;
}

export interface RunDataParams {
  variables?: string[];
  start_time?: number;
  end_time?: number;
}

export const runsAPI = {
  list: (params?: RunsListParams) =>
    apiClient.get<RunListResponse>('/runs', {
      params: params as Record<string, string | number | boolean>,
      schema: RunListResponseSchema,
    }),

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
