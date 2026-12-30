import { experimentEtag } from '@/lib/api/entity-tag';
import {
  type ExperimentCreate,
  ExperimentLifecycleTimestampsSchema,
  ExperimentListTimestampsSchema,
  type ExperimentStatusFilter,
} from '@/lib/validation/experiments.schema';
import type { components, paths } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type Experiment = Schemas['ExperimentRead'];
export type ExperimentDetail = Schemas['ExperimentDetail'];
export type ExperimentReceipt = Schemas['CommandReceiptRead'];

export type ExperimentUpdate =
  paths['/api/experiments/{experiment_id}']['patch']['requestBody']['content']['application/json'];

export interface ExperimentsListParams {
  status?: readonly ExperimentStatusFilter[];
  search?: string;
  limit?: number;
  offset?: number;
}

export const experimentsAPI = {
  list: (params?: ExperimentsListParams, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments',
      { params: { query: params && { ...params, status: params.status?.slice() } } },
      { ...config, params: undefined, schema: ExperimentListTimestampsSchema }
    ),

  get: (
    experimentId: string,
    config: RequestConfig = {},
    query?: paths['/api/experiments/{experiment_id}']['get']['parameters']['query']
  ) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}',
      { params: { path: { experiment_id: experimentId }, query } },
      { ...config, schema: ExperimentLifecycleTimestampsSchema }
    ),
  create: (body: ExperimentCreate, key: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/experiments',
      { body, params: { header: { 'Idempotency-Key': key } } },
      { ...config, headers: undefined }
    ),
  update: (
    id: string,
    body: ExperimentUpdate,
    key: string,
    revision: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'patch',
      '/api/experiments/{experiment_id}',
      {
        body,
        params: {
          path: { experiment_id: id },
          header: {
            'Idempotency-Key': key,
            'If-Match': experimentEtag({ id, record_revision: revision }),
          },
        },
      },
      { ...config, headers: undefined }
    ),
  activity: (id: string, offset: number, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/activity',
      { params: { path: { experiment_id: id }, query: { limit: 20, offset } } },
      { ...config, params: undefined }
    ),
  owners: (search: string, offset: number, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments/owners',
      { params: { query: { search: search.trim() || undefined, limit: 20, offset } } },
      { ...config, params: undefined }
    ),
  facets: (search: string, offset: number, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments/facets',
      { params: { query: { search: search.trim() || undefined, limit: 20, offset } } },
      { ...config, params: undefined }
    ),
};
