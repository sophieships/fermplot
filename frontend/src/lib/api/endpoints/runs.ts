import type { RequiredChangeReason } from '@/lib/change-reason';
import type { DataRevision } from '@/lib/validation/common.schema';
import type { RunSummaryAggregation } from '@/lib/validation/run-summaries.schema';
import {
  LIVE_SERIES_REPRESENTATION,
  type ParsedRunComparisonRequest,
  type RunComparisonRequest,
  RunComparisonRequestSchema,
  type RunSortField,
  type RunSortOrder,
  type RunUpdate,
  RunUpdateSchema,
} from '@/lib/validation/runs.schema';
import { runDataCommandHeaders } from '../entity-tag';
import type { components } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
import { parseRequest } from '../parse-request';
import type { RequestConfig } from '../types';
import { decodeComparison, decodeRunData } from './run-series';

export type {
  RunAssayResult,
  RunComparisonAssaySeries,
  RunComparisonResponse,
  RunComparisonSeries,
  RunDataResponse,
  RunDataVariable,
} from './run-series';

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
export type RunComparisonMissingReason = Schemas['RunComparisonMissingSeries']['reason'];
export type RunComparisonWarning = Schemas['RunComparisonWarning'];
export type RunComparisonWarningCode = RunComparisonWarning['code'];
export type RunQualityExclusion = Schemas['RunQualityExclusion'];
export type RunEligibilityExclusion = Schemas['RunEligibilityExclusion'];
export type RunEventSummary = Schemas['RunEventSummary'];
export type KindedRunEventSummary = Schemas['KindedRunEventSummary'];
export type ClassifiedRunEvent = Schemas['ClassifiedRunEventRead'];
export type EventFile = Schemas['EventFile'];
export type EventConfirmation = Schemas['EventConfirmation'];
export type EventPreview = Schemas['EventPreview'];
export type RunEventUpdate = Schemas['RunEventUpdate'];
export type RunOperationModeUpdate = Schemas['RunOperationModeUpdate'];
export type RunEventsResponse = Schemas['RunEventsResponse'];
export type ProcessPhase = Schemas['ProcessPhaseRead'];
export type RunDataWarning = Schemas['RunDataWarning'];
export type RunDataUnresolvedUnit = Schemas['RunDataUnresolvedUnit'];
export type RunAcquisitionPage = Schemas['RunAcquisitionPage'];
export type QuantityCommand =
  | Schemas['DeclareQuantity']
  | Schemas['EditQuantity']
  | Schemas['RemoveQuantity']
  | Schemas['RecomputeQuantity'];
export type QuantitySpec = Schemas['DeclareQuantity']['spec'];
export type QuantitySeries = Schemas['QuantitySeries'];
export type QuantityRead = Schemas['QuantityRead'];

export type RunReceipt = Schemas['RunCommandReceiptRead'];

export interface RunsListParams {
  unassigned?: boolean;
  flagged?: boolean;
  ids?: readonly string[];
  experiment_id?: string;
  status?: readonly Schemas['RunStatus'][];
  // A date-only `YYYY-MM-DD` bound names that whole day in the reader's zone.
  started_after?: string;
  started_before?: string;
  search?: string;
  program?: string;
  site?: string;
  scale_l_min?: number;
  scale_l_max?: number;
  organism?: string;
  strain?: string[];
  medium?: string[];
  strain_medium_match?: 'and' | 'or';
  product?: string;
  model_key?: string;
  operation_mode?: string;
  campaign?: string;
  seed?: number;
  seed_source?: string;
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
export function listQuery(params: RunsListParams) {
  return {
    ...params,
    ids: params.ids?.slice(),
    status: params.status?.slice(),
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
  series_representation?: typeof LIVE_SERIES_REPRESENTATION;
  catalog?: string;
  rev?: DataRevision;
  release?: string;
  max_points?: number;
  quality?: string;
  metrics?: readonly [string, ...string[]];
  start_hours?: number;
  end_hours?: number;
}

export type PcaRequest = Schemas['PcaRequest'];
export type PcaResponse = Schemas['PcaResponse'];

export const runsAPI = {
  seedTrain: () => openapiRequest('get', '/api/seed-links', {}),
  editSeedLinks: (runId: string, body: Schemas['SeedLinkChange'], key: string) =>
    openapiRequest('post', '/api/runs/{run_id}/seed-links', {
      params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
      body,
    }),
  pca: (body: PcaRequest, config: RequestConfig = {}) =>
    openapiRequest('post', '/api/runs/compare/pca', { body }, config),

  list: (params?: RunsListParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs',
      { params: { query: params ? listQuery(params) : undefined } },
      { ...config, params: undefined }
    ),

  facets: (
    params?: Omit<RunsListParams, 'limit' | 'offset' | 'sort' | 'order'>,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/runs/facets',
      { params: { query: params ? listQuery(params) : undefined } },
      { ...config, params: undefined }
    ),

  summary: (params: RunsSummaryParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/summary',
      {
        params: {
          query: {
            ids: [...params.ids],
            columns: params.columns?.slice(),
            sparkline: params.sparkline || undefined,
          },
        },
      },
      { ...config, params: undefined }
    ),

  comparisonMetrics: (runIds: string[], config: RequestConfig = {}) =>
    openapiRequest('post', '/api/runs/compare/metrics', { body: { run_ids: runIds } }, config),

  compare: async (
    request: Omit<RunComparisonRequest, 'series_representation'>,
    config: RequestConfig = {}
  ) => {
    const body: ParsedRunComparisonRequest = parseRequest(RunComparisonRequestSchema, {
      ...request,
      series_representation: LIVE_SERIES_REPRESENTATION,
    });
    return decodeComparison(await openapiRequest('post', '/api/runs/compare', { body }, config));
  },

  get: (runId: string, config: RequestConfig = {}) =>
    openapiRequest('get', '/api/runs/{run_id}', { params: { path: { run_id: runId } } }, config),

  getConditional: (runId: string, etag?: string, config: RequestConfig = {}) =>
    openapiConditional(
      '/api/runs/{run_id}',
      {
        params: { path: { run_id: runId }, header: etag ? { 'if-none-match': etag } : undefined },
      },
      config
    ),

  getData: (runId: string, params?: RunDataParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/data',
      {
        params: {
          path: { run_id: runId },
          query: {
            ...params,
            metrics: params?.metrics?.slice(),
            series_representation: LIVE_SERIES_REPRESENTATION,
          },
        },
      },
      { ...config, params: undefined }
    ).then(decodeRunData),

  getEvents: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/events',
      { params: { path: { run_id: runId } } },
      config
    ),

  previewEvents: (runId: string, body: EventFile) =>
    openapiRequest('post', '/api/runs/{run_id}/event-import/preview', {
      params: { path: { run_id: runId } },
      body,
    }),

  importEvents: (runId: string, body: EventConfirmation, key: string) =>
    openapiRequest('post', '/api/runs/{run_id}/event-import', {
      params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
      body,
    }),

  eventKinds: (config: RequestConfig = {}) => openapiRequest('get', '/api/event-kinds', {}, config),

  operationModes: (config: RequestConfig = {}) =>
    openapiRequest('get', '/api/operation-modes', {}, config),

  updateEvent: (
    runId: string,
    eventId: string,
    body: RunEventUpdate,
    revision: DataRevision,
    key: string
  ) =>
    openapiRequest('patch', '/api/runs/{run_id}/events/{event_id}', {
      params: {
        path: { run_id: runId, event_id: eventId },
        header: runDataCommandHeaders(runId, revision, key),
      },
      body,
    }),

  updateOperationMode: (
    runId: string,
    body: RunOperationModeUpdate,
    revision: DataRevision,
    key: string
  ) =>
    openapiRequest('put', '/api/runs/{run_id}/operation-mode', {
      params: { path: { run_id: runId }, header: runDataCommandHeaders(runId, revision, key) },
      body,
    }),

  acquisitions: (
    runId: string,
    params: { source_kind?: 'timeseries' | 'assay'; limit?: number } = {},
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/acquisitions',
      { cache: 'no-store', params: { path: { run_id: runId }, query: params } },
      { ...config, params: undefined }
    ),

  quantities: (runId: string, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/quantities',
      {
        cache: 'no-store',
        params: { path: { run_id: runId } },
      },
      config
    ),
  quantityReadings: (
    runId: string,
    analysisId: string,
    offset: number,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/quantities/readings',
      {
        cache: 'no-store',
        params: { path: { run_id: runId }, query: { analysis_id: analysisId, offset } },
      },
      config
    ),
  quantityInputs: (runId: string, suspect: boolean, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/runs/{run_id}/quantities/inputs',
      {
        cache: 'no-store',
        params: { path: { run_id: runId }, query: { include_suspect: suspect } },
      },
      config
    ),
  previewQuantity: (runId: string, spec: QuantitySpec) =>
    openapiRequest('post', '/api/runs/{run_id}/quantities/preview', {
      body: spec,
      params: { path: { run_id: runId } },
    }),
  writeQuantity: (runId: string, body: QuantityCommand, key: string) =>
    openapiRequest('post', '/api/runs/{run_id}/quantities', {
      body,
      params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
    }),

  // `async`, like `compare`: a body `parseRequest` rejects must arrive as a rejection, not a
  // synchronous throw past the caller's `catch`.
  update: async (runId: string, body: RunUpdate, key: string) =>
    openapiRequest('patch', '/api/runs/{run_id}', {
      body: parseRequest(RunUpdateSchema, body),
      params: { path: { run_id: runId }, header: { 'Idempotency-Key': key } },
    }),

  archive: (runId: string, key: string, changeReason: RequiredChangeReason, reason?: string) =>
    openapiRequest('delete', '/api/runs/{run_id}', {
      params: {
        path: { run_id: runId },
        header: { 'Idempotency-Key': key },
        query: {
          change_reason: changeReason.change_reason,
          ...(changeReason.change_reason_note
            ? { change_reason_note: changeReason.change_reason_note }
            : {}),
          ...(reason ? { reason } : {}),
        },
      },
    }),
};
