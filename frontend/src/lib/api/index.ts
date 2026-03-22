// Core exports
export { APIClient, apiClient } from './client';

// Only backend-backed endpoint clients are promoted through this barrel.
export {
  type MetricCreateDTO,
  type MetricResolveRequest,
  type MetricsListParams,
  type MetricUpdateDTO,
  metricsAPI,
  type SubMetricDTO,
} from './endpoints/metrics';
export * from './errors';
export {
  type ErrorInterceptor,
  interceptors,
  type RequestInterceptor,
  type ResponseInterceptor,
  setupDefaultInterceptors,
} from './interceptors';
export * from './types';
