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
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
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
function listQuery(params: RunsListParams) {
  return {
    ...params,
    ids: params.ids?.slice(),
    // The filter callers pass strings. Keep backend validation of those values.
    status: params.status?.slice() as Schemas['RunStatus'][] | undefined,
    tag: params.tag?.slice(),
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

export const runsAPI = {
  list: (params?: RunsListParams, config: RequestConfig = {}) =>
    openapiRequest(
      (client) =>
        client.GET('/api/runs', {
          params: { query: params ? listQuery(params) : undefined },
        }),
      { ...config, params: undefined }
    ),

  facets: (
    params?: Omit<RunsListParams, 'limit' | 'offset' | 'sort' | 'order'>,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      (client) =>
        client.GET('/api/runs/facets', {
          params: { query: params ? listQuery(params) : undefined },
        }),
      { ...config, params: undefined }
    ),

  summary: (params: RunsSummaryParams, config: RequestConfig = {}) =>
    openapiRequest(
      (client) =>
        client.GET('/api/runs/summary', {
          params: {
            query: {
              ids: [...params.ids],
              columns: params.columns?.slice(),
              sparkline: params.sparkline || undefined,
            },
          },
        }),
      { ...config, params: undefined }
    ),

  compare: async (
    request: Omit<RunComparisonRequest, 'series_representation'>,
    config: RequestConfig = {}
  ) => {
    const body: ParsedRunComparisonRequest = parseRequest(RunComparisonRequestSchema, {
      ...request,
      series_representation: SERIES_REPRESENTATION,
    });
    return openapiRequest(
      (client) =>
        client.POST('/api/runs/compare', {
          body: {
            ...body,
            alignment: body.alignment ?? 'relative',
            max_points_per_series: body.max_points_per_series ?? 1000,
          },
        }),
      config
    );
  },

  get: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      (client) => client.GET('/api/runs/{run_id}', { params: { path: { run_id: runId } } }),
      config
    ),

  getConditional: (runId: string, etag?: string, config: RequestConfig = {}) =>
    openapiConditional(
      (client) =>
        client.GET('/api/runs/{run_id}', {
          params: { path: { run_id: runId }, header: etag ? { 'if-none-match': etag } : undefined },
        }),
      config
    ),

  getData: (runId: string, params?: RunDataParams, config: RequestConfig = {}) =>
    openapiRequest(
      (client) =>
        client.GET('/api/runs/{run_id}/data', {
          params: {
            path: { run_id: runId },
            query: {
              ...params,
              metrics: params?.metrics?.slice(),
              series_representation: SERIES_REPRESENTATION,
            },
          },
        }),
      { ...config, params: undefined }
    ),

  getEvents: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      (client) => client.GET('/api/runs/{run_id}/events', { params: { path: { run_id: runId } } }),
      config
    ),

  acquisitions: (
    runId: string,
    params: { source_kind?: 'timeseries' | 'assay'; limit?: number } = {},
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      (client) =>
        client.GET('/api/runs/{run_id}/acquisitions', {
          cache: 'no-store',
          params: { path: { run_id: runId }, query: params },
        }),
      { ...config, params: undefined }
    ),

  growthSuggestion: (
    runId: string,
    params: { metric_id?: string; quality?: 'good' | 'good,suspect' } = {},
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      (client) =>
        client.GET('/api/runs/{run_id}/growth-suggestion', {
          cache: 'no-store',
          params: { path: { run_id: runId }, query: params },
        }),
      { ...config, params: undefined }
    ),

  // `async`, like `compare`: a body `parseRequest` rejects must arrive as a rejection, not a
  // synchronous throw past the caller's `catch`.
  update: async (runId: string, body: RunUpdate, key: string) =>
    openapiRequest((client) =>
      client.PATCH('/api/runs/{run_id}', {
        body: parseRequest(RunUpdateSchema, body),
        params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
      })
    ),

  // `reason` stays optional here because the route accepts calls without one; requiring it
  // is the form's job.
  archive: (runId: string, key: string, reason?: string) =>
    openapiRequest((client) =>
      client.DELETE('/api/runs/{run_id}', {
        params: {
          path: { run_id: runId },
          header: { 'Idempotency-Key': key },
          query: reason ? { reason } : undefined,
        },
      })
    ),
};
