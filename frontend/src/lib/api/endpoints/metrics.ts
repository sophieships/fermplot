import type { components, paths } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

type Schemas = components['schemas'];
export type Metric = Schemas['MetricResponse'];
export type MetricListItem = Schemas['MetricListItem'];
export type MeasurementCategory = NonNullable<MetricListItem['measurement_category']>;
export type QuantityKind = NonNullable<Metric['quantity_kind']>;
export type SubMetric = Schemas['SubMetricResponse'];
export type MetricListResponse = Pick<Schemas['MetricListResponse'], 'metrics' | 'total'>;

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

interface SubMetricDTO {
  code: string;
  display_name: string;
  priority: number;
}

export interface MetricCreateDTO {
  display_name: string;
  description?: string | null;
  measurement_category?: MeasurementCategory | null;
  default_unit_id?: string | null;
  quantity_kind?: QuantityKind | null;
  species?: string | null;
  is_timeseries?: boolean;
  alternative_names?: string[];
  sub_metrics?: SubMetricDTO[];
  validation_min?: number | null;
  validation_max?: number | null;
}

export type MetricUpdateDTO = Partial<MetricCreateDTO>;

function normalizeMetricList(
  response: MetricListResponse | { items: MetricListItem[]; total: number }
): MetricListResponse {
  const { total } = response;
  return { metrics: 'metrics' in response ? response.metrics : response.items, total };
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

  review: (code: string) =>
    openapiRequest('post', '/api/metrics/{code}/review', { params: { path: { code } } }),
};
