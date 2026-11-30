import type { components } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export type ResponseInputRun = components['schemas']['ResponseInputRun'];

type DiscoverySelection = { ids?: readonly string[]; limit?: number; offset?: number };
export type InputRunParams = DiscoverySelection & {
  include_references?: boolean;
  include_archived?: boolean;
  search?: string;
};
export type InputInstanceParams = DiscoverySelection & {
  as_reference?: boolean;
  source_kind?: 'timeseries' | 'assay';
  search?: string;
  event_type?: string;
  phase_type?: string;
};

export const responseInputAPI = {
  runs: (studyId: string, params: InputRunParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/response-input-runs',
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: studyId },
          query: { ...params, ids: params.ids?.slice() },
        },
      },
      { ...config, params: undefined }
    ),
  acquisitions: (
    studyId: string,
    runId: string,
    params: InputInstanceParams,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/response-input-runs/{run_id}/acquisitions',
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: studyId, run_id: runId },
          query: { ...params, ids: params.ids?.slice() },
        },
      },
      { ...config, params: undefined }
    ),
  events: (
    studyId: string,
    runId: string,
    params: InputInstanceParams,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/response-input-runs/{run_id}/events',
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: studyId, run_id: runId },
          query: { ...params, ids: params.ids?.slice() },
        },
      },
      { ...config, params: undefined }
    ),
  phases: (
    studyId: string,
    runId: string,
    params: InputInstanceParams,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/response-input-runs/{run_id}/phases',
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: studyId, run_id: runId },
          query: { ...params, ids: params.ids?.slice() },
        },
      },
      { ...config, params: undefined }
    ),
  metrics: (ids: readonly string[], config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/metric-types/selected',
      { cache: 'no-store', params: { query: { ids: ids.slice() } } },
      { ...config, params: undefined }
    ),
};
