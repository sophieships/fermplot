import {
  type ParsedRunComparisonRequest,
  type ProcessPhaseListResponse,
  ProcessPhaseListResponseSchema,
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
  type RunSortField,
  type RunSortOrder,
  type RunUpdate,
  RunUpdateSchema,
} from '@/lib/validation/runs.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import type { RequestConfig } from '../types';

export type {
  RunComparisonRequest,
  RunComparisonResponse,
  RunUpdate,
} from '@/lib/validation/runs.schema';

// Same shape as `curation.ts`: a body the server would 422 is rejected here, so a caller
// never has to tell a validation failure from a permission one.
function parseRequest<T>(schema: { parse: (value: unknown) => T }, data: unknown): T {
  try {
    return schema.parse(data);
  } catch (error) {
    throw new ValidationError('Request validation failed', error);
  }
}

export interface RunsListParams {
  experiment_id?: string;
  /**
   * Repeatable: the filter chip reads "status is any of completed, failed", and the client
   * serialises an array as one `?status=` per value.
   */
  status?: readonly string[];
  /** Inclusive `YYYY-MM-DD` bounds on the run's absolute start. */
  started_after?: string;
  started_before?: string;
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
  /**
   * Server-side ordering. The list is paged, so the only ordering a reader can act on is
   * the one the database applied -- sorting the 50 rows already on screen cannot answer
   * "the oldest run in this workspace" (#560). Omitted, the server returns newest first.
   */
  sort?: RunSortField;
  order?: RunSortOrder;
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

  facets: (
    params?: Omit<RunsListParams, 'limit' | 'offset' | 'sort' | 'order'>,
    config: RequestConfig = {}
  ) =>
    apiClient.get<RunFacetsResponse>('/runs/facets', {
      ...config,
      params: params ? { ...params } : undefined,
      schema: RunFacetsResponseSchema,
    }),

  compare: async (request: RunComparisonRequest, config: RequestConfig = {}) => {
    const body: ParsedRunComparisonRequest = parseRequest(RunComparisonRequestSchema, request);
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

  /** The run's phases, which the chart draws as a band behind the curves. */
  getPhases: (runId: string, config: RequestConfig = {}) =>
    apiClient.get<ProcessPhaseListResponse>(`/runs/${encodeURIComponent(runId)}/phases`, {
      ...config,
      schema: ProcessPhaseListResponseSchema,
    }),

  /**
   * Rename a run, edit its description, or restore an archived one. Scientist or above.
   *
   * `async` for the same reason `compare` is: a caller awaits one promise, so a rejected
   * body has to arrive as a rejection rather than a synchronous throw past its `catch`.
   */
  update: async (runId: string, body: RunUpdate, config: RequestConfig = {}) =>
    apiClient.patch<RunDetail>(
      `/runs/${encodeURIComponent(runId)}`,
      parseRequest(RunUpdateSchema, body),
      { ...config, schema: RunDetailSchema }
    ),

  /**
   * Archive a run. Admin only, and reversible: the route soft-deletes by setting
   * `status = 'archived'` and answers `204`, so there is no body to validate.
   *
   * `reason` is the archiver's own words for why, recorded in the audit trail. The server
   * accepts the call without one — the route is idempotent and has to stay callable by a
   * client that predates the field — so requiring it is the form's job.
   */
  archive: (runId: string, reason?: string, config: RequestConfig = {}) =>
    apiClient.delete<null>(`/runs/${encodeURIComponent(runId)}`, {
      ...config,
      params: reason ? { reason } : undefined,
    }),
};
