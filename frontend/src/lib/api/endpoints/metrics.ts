import {
  type MeasurementCategory,
  type Metric,
  type MetricListResponse,
  MetricListResponseSchema,
  type MetricResolveResponse,
  MetricResolveResponseSchema,
  MetricSchema,
} from '@/lib/validation/metrics.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export interface MetricsListParams {
  measurement_category?: MeasurementCategory;
  search?: string;
  include_inactive?: boolean;
  include_unreviewed?: boolean;
  limit?: number;
  offset?: number;
}

export interface SubMetricDTO {
  code: string;
  display_name: string;
  priority: number;
}

export interface MetricCreateDTO {
  display_name: string;
  description?: string | null;
  measurement_category?: MeasurementCategory | null;
  default_unit_id?: string | null;
  molar_mass?: number | null;
  is_timeseries?: boolean;
  alternative_names?: string[];
  sub_metrics?: SubMetricDTO[];
  validation_min?: number | null;
  validation_max?: number | null;
}

export type MetricUpdateDTO = Partial<MetricCreateDTO>;

export interface MetricResolveRequest {
  column_names: string[];
}

export const metricsAPI = {
  list: (params?: MetricsListParams, config: RequestConfig = {}) =>
    apiClient.get<MetricListResponse>('/metrics', {
      ...config,
      params: params as Record<string, string | number | boolean>,
      schema: MetricListResponseSchema,
    }),

  get: (code: string) =>
    apiClient.get<Metric>(`/metrics/${encodeURIComponent(code)}`, {
      schema: MetricSchema,
    }),

  create: (data: MetricCreateDTO) =>
    apiClient.post<Metric>('/metrics', data, {
      schema: MetricSchema,
    }),

  update: (code: string, data: MetricUpdateDTO) =>
    apiClient.put<Metric>(`/metrics/${encodeURIComponent(code)}`, data, {
      schema: MetricSchema,
    }),

  delete: (code: string) => apiClient.delete<void>(`/metrics/${encodeURIComponent(code)}`),

  review: (code: string) =>
    apiClient.post<Metric>(`/metrics/${encodeURIComponent(code)}/review`, null, {
      schema: MetricSchema,
    }),

  resolve: (data: MetricResolveRequest) =>
    apiClient.post<MetricResolveResponse>('/metrics/resolve', data, {
      schema: MetricResolveResponseSchema,
    }),
};
