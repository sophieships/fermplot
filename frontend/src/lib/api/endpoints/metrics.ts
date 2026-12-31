import type { components, paths } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type MetricApproval = Schemas['MetricApproval'];
export type Metric = Schemas['MetricResponse'];
export type MetricListItem = Schemas['MetricListItem'];
export type MeasurementCategory = NonNullable<MetricListItem['measurement_category']>;
export type QuantityKind = NonNullable<Metric['quantity_kind']>;
export type SubMetric = Schemas['SubMetricResponse'];
export type MetricListResponse = Pick<
  Schemas['MetricListResponse'],
  'metrics' | 'total' | 'approved_codes'
>;

export interface MetricsListParams {
  measurement_category?: MeasurementCategory;
  quantity_kind?: QuantityKind[];
  species?: string;
  response_quantity?: NonNullable<
    paths['/api/metrics']['get']['parameters']['query']
  >['response_quantity'];
  search?: string;
  include_inactive?: boolean;
  include_unreviewed?: boolean;
  limit?: number;
  offset?: number;
}

export type MetricCreateDTO = Schemas['MetricCreate'];
export type MetricUpdateDTO = Schemas['MetricUpdate'];

function normalizeMetricList(
  response: MetricListResponse | { items: MetricListItem[]; total: number }
): MetricListResponse {
  const { total } = response;
  return {
    metrics: 'metrics' in response ? response.metrics : response.items,
    total,
    approved_codes: 'approved_codes' in response ? response.approved_codes : [],
  };
}

export const metricsAPI = {
  list: async (params?: MetricsListParams, config: RequestConfig = {}) =>
    normalizeMetricList(
      await openapiRequest(
        'get',
        '/api/metrics',
        { params: { query: params } },
        { ...config, params: undefined, schema: undefined }
      )
    ),

  get: (code: string) =>
    openapiRequest('get', '/api/metrics/{code}', { params: { path: { code } } }),

  create: (data: MetricCreateDTO) => openapiRequest('post', '/api/metrics', { body: data }),

  update: (code: string, data: MetricUpdateDTO) =>
    openapiRequest('put', '/api/metrics/{code}', { params: { path: { code } }, body: data }),

  delete: (code: string) =>
    openapiRequest('delete', '/api/metrics/{code}', { params: { path: { code } } }),

  approve: (code: string, approval: MetricApproval) =>
    openapiRequest('post', '/api/metrics/{code}/review', {
      params: { path: { code } },
      body: approval,
    }),

  review: (code: string) =>
    openapiRequest('post', '/api/metrics/{code}/review', { params: { path: { code } } }),
};
