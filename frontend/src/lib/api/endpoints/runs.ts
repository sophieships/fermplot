import { SERIES_REPRESENTATION } from '@/lib/validation/series.schema';
import type { DataRevision } from '@/lib/validation/common.schema';
import {
  type ParsedRunComparisonRequest,
  type RunComparisonRequest,
  RunComparisonRequestSchema,
  type RunSortField,
  type RunSortOrder,
  type RunUpdate,
  RunUpdateSchema,
} from '@/lib/validation/runs.schema';
import type { RunSummaryAggregation } from '@/lib/validation/run-summaries.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];

export type RunSummary = Schemas['RunSummary'];
export type RunListItem = Schemas['RunListItem'];
export type RunListResponse = Schemas['RunListResponse'];
export type RunDetail = Schemas['RunDetail'];
export type RunFacetField = Schemas['RunFacetField'];
export type RunFacets = Schemas['RunFacets'];
export type RunFacetsResponse = Schemas['RunFacetsResponse'];
export type RunSummaryResponse = Schemas['RunSummaryResponse'];
export type RunSummaryEntry = Schemas['RunSummaryEntry'];
export type RunSummarySparkline = Schemas['RunSummarySparkline'];
export type RunSummaryUnavailableReason = NonNullable<
  RunSummaryEntry['sparkline_unavailable_reason']
>;
export type RunComparisonResponse = Schemas['RunComparisonResponse'];
export type RunComparisonSeries = Schemas['RunComparisonSeries'];
export type RunComparisonMissingReason = Schemas['RunComparisonMissingSeries']['reason'];
export type RunComparisonWarning = Schemas['RunComparisonWarning'];
export type RunComparisonWarningCode = RunComparisonWarning['code'];
export type RunQualityExclusion = Schemas['RunQualityExclusion'];
export type RunEligibilityExclusion = Schemas['RunEligibilityExclusion'];
export type RunEventSummary = Schemas['RunEventSummary'];
export type RunEventsResponse = Schemas['RunEventsResponse'];
export type ProcessPhase = Schemas['ProcessPhaseRead'];
export type RunDataResponse = Schemas['RunDataResponse'];
export type RunDataVariable = Schemas['RunDataVariable'];
export type RunDataWarning = Schemas['RunDataWarning'];
export type RunDataUnresolvedUnit = Schemas['RunDataUnresolvedUnit'];
export type RunAssayResult = Schemas['AssayResultRead'];
export type RunAcquisitionPage = Schemas['RunAcquisitionPage'];
export type GrowthSuggestion = Schemas['GrowthSuggestionRead'];
export type GrowthSuggestionCandidate = Schemas['SuggestionCandidate'];
export type RunReceipt = Schemas['RunCommandReceiptRead'];

function parseRequest<T>(schema: { parse: (value: unknown) => T }, data: unknown): T {
  try {
    return schema.parse(data);
  } catch (error) {
    throw new ValidationError('Request validation failed', error);
  }
}

export interface RunsListParams {
  unassigned?: boolean;
  flagged?: boolean;
  ids?: readonly string[];
  experiment_id?: string;
  status?: readonly string[];
  // A date-only `YYYY-MM-DD` bound names that whole day in the reader's zone.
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
  sort?: RunSortField;
  order?: RunSortOrder;
  limit?: number;
  offset?: number;
}

const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;

function localMidnight(value: string | undefined, dayOffset: number): string | undefined {
  const match = value === undefined ? undefined : DATE_ONLY.exec(value);
  if (!match) return value;
  const [, year, month, day] = match;
  return new Date(Number(year), Number(month) - 1, Number(day) + dayOffset).toISOString();
}

// The backend reads a date-only bound as a UTC day, but the runs table shows start dates in
// the reader's zone, so the day is sent as the reader's local midnights.
function localDayBounds(params: RunsListParams) {
  return {
    ...params,
    started_after: localMidnight(params.started_after, 0),
    started_before: localMidnight(params.started_before, 1),
  };
}

export function metricColumnParam(code: string, aggregation: RunSummaryAggregation): string {
  return `metric:${code}:${aggregation}`;
}

interface RunsSummaryParams {
  ids: readonly string[];
  columns?: readonly string[];
  sparkline?: string;
}

export interface RunDataParams {
  series_representation?: typeof SERIES_REPRESENTATION;
  catalog?: string;
  rev?: DataRevision;
  release?: string;
  max_points?: number;
  quality?: string;
  metrics?: readonly [string, ...string[]];
  start_hours?: number;
  end_hours?: number;
}

function command(key: string): RequestConfig {
  return { headers: { 'Idempotency-Key': key } };
}

export const runsAPI = {
  list: (params?: RunsListParams, config: RequestConfig = {}) =>
    apiClient.get<RunListResponse>('/runs', {
      ...config,
      params: params ? localDayBounds(params) : undefined,
    }),

  facets: (
    params?: Omit<RunsListParams, 'limit' | 'offset' | 'sort' | 'order'>,
    config: RequestConfig = {}
  ) =>
    apiClient.get<RunFacetsResponse>('/runs/facets', {
      ...config,
      params: params ? localDayBounds(params) : undefined,
    }),

  summary: (params: RunsSummaryParams, config: RequestConfig = {}) =>
    apiClient.get<RunSummaryResponse>('/runs/summary', {
      ...config,
      params: {
        ids: params.ids,
        ...(params.columns?.length ? { columns: params.columns } : {}),
        ...(params.sparkline ? { sparkline: params.sparkline } : {}),
      },
    }),

  compare: async (
    request: Omit<RunComparisonRequest, 'series_representation'>,
    config: RequestConfig = {}
  ) => {
    const body: ParsedRunComparisonRequest = parseRequest(RunComparisonRequestSchema, {
      ...request,
      series_representation: SERIES_REPRESENTATION,
    });
    return apiClient.post<RunComparisonResponse>('/runs/compare', body, config);
  },

  get: (runId: string, config: RequestConfig = {}) =>
    apiClient.get<RunDetail>(`/runs/${encodeURIComponent(runId)}`, config),

  getConditional: (runId: string, etag?: string, config: RequestConfig = {}) => {
    const headers = new Headers(config.headers);
    if (etag) headers.set('If-None-Match', etag);
    return apiClient.getConditional<RunDetail>(`/runs/${encodeURIComponent(runId)}`, {
      ...config,
      headers,
    });
  },

  getData: (runId: string, params?: RunDataParams, config: RequestConfig = {}) =>
    apiClient.get<RunDataResponse>(`/runs/${encodeURIComponent(runId)}/data`, {
      ...config,
      params: { ...params, series_representation: SERIES_REPRESENTATION },
    }),

  getEvents: (runId: string, config: RequestConfig = {}) =>
    apiClient.get<RunEventsResponse>(`/runs/${encodeURIComponent(runId)}/events`, config),

  acquisitions: (
    runId: string,
    params: { source_kind?: 'timeseries' | 'assay'; limit?: number } = {},
    config: RequestConfig = {}
  ) =>
    apiClient.get<RunAcquisitionPage>(`/runs/${encodeURIComponent(runId)}/acquisitions`, {
      ...config,
      cache: 'no-store',
      params,
    }),

  growthSuggestion: (
    runId: string,
    params: { metric_id?: string; quality?: 'good' | 'good,suspect' } = {},
    config: RequestConfig = {}
  ) =>
    apiClient.get<GrowthSuggestion>(`/runs/${encodeURIComponent(runId)}/growth-suggestion`, {
      ...config,
      cache: 'no-store',
      params,
    }),

  // `async`, like `compare`: a body `parseRequest` rejects must arrive as a rejection, not a
  // synchronous throw past the caller's `catch`.
  update: async (runId: string, body: RunUpdate, key: string) =>
    apiClient.patch<RunReceipt>(
      `/runs/${encodeURIComponent(runId)}`,
      parseRequest(RunUpdateSchema, body),
      command(key)
    ),

  // `reason` stays optional here because the route accepts calls without one; requiring it
  // is the form's job.
  archive: (runId: string, key: string, reason?: string) =>
    apiClient.delete<RunReceipt>(`/runs/${encodeURIComponent(runId)}`, {
      ...command(key),
      params: reason ? { reason } : undefined,
    }),
};
