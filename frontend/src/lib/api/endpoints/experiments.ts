import { experimentEtag } from '@/lib/api/entity-tag';
import {
  ExperimentActivitySchema,
  type ExperimentCreate,
  type ExperimentDetail,
  ExperimentDetailSchema,
  ExperimentFacetsSchema,
  type ExperimentListResponse,
  ExperimentListResponseSchema,
  ExperimentOwnersSchema,
  ExperimentReceiptSchema,
  type ExperimentStatusFilter,
} from '@/lib/validation/experiments.schema';
import { apiClient } from '../client';
import type { paths } from '../generated/openapi';
import type { RequestConfig } from '../types';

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
    apiClient.get<ExperimentListResponse>('/experiments', {
      ...config,
      params: params ? { ...params } : undefined,
      schema: ExperimentListResponseSchema,
    }),

  get: (experimentId: string, config: RequestConfig = {}) =>
    apiClient.get<ExperimentDetail>(`/experiments/${encodeURIComponent(experimentId)}`, {
      ...config,
      schema: ExperimentDetailSchema,
    }),
  create: (body: ExperimentCreate, key: string, config: RequestConfig = {}) =>
    apiClient
      .post('/experiments', body, {
        ...config,
        headers: { 'Idempotency-Key': key },
        schema: ExperimentReceiptSchema,
      })
      .then((value) => ExperimentReceiptSchema.parse(value)),
  update: (
    id: string,
    body: ExperimentUpdate,
    key: string,
    revision: string,
    config: RequestConfig = {}
  ) =>
    apiClient
      .patch(`/experiments/${encodeURIComponent(id)}`, body, {
        ...config,
        headers: {
          'Idempotency-Key': key,
          'If-Match': experimentEtag({ id, record_revision: revision }),
        },
        schema: ExperimentReceiptSchema,
      })
      .then((value) => ExperimentReceiptSchema.parse(value)),
  activity: (id: string, offset: number, config: RequestConfig = {}) =>
    apiClient
      .get(`/experiments/${encodeURIComponent(id)}/activity`, {
        ...config,
        params: { limit: 20, offset },
        schema: ExperimentActivitySchema,
      })
      .then((value) => ExperimentActivitySchema.parse(value)),
  owners: (search: string, offset: number, config: RequestConfig = {}) =>
    apiClient
      .get('/experiments/owners', {
        ...config,
        params: { search: search.trim() || undefined, limit: 20, offset },
        schema: ExperimentOwnersSchema,
      })
      .then((value) => ExperimentOwnersSchema.parse(value)),
  facets: (search: string, offset: number, config: RequestConfig = {}) =>
    apiClient
      .get('/experiments/facets', {
        ...config,
        params: { search: search.trim() || undefined, limit: 20, offset },
        schema: ExperimentFacetsSchema,
      })
      .then((value) => ExperimentFacetsSchema.parse(value)),
};
