// Core exports
export { APIClient, apiClient } from './client';

// Only backend-backed endpoint clients are promoted through this barrel.
export { type AnalysisRunsListParams, analysisAPI } from './endpoints/analysis';
export { curationAPI } from './endpoints/curation';
export {
  type Experiment,
  type ExperimentListResponse,
  type ExperimentStatusFilter,
  type ExperimentsListParams,
  experimentsAPI,
} from './endpoints/experiments';
export { type IngestionsListParams, ingestionsAPI } from './endpoints/ingestions';
export {
  type MetricMappingListParams,
  metricMappingsAPI,
} from './endpoints/metric-mappings';
export {
  type MetricCreateDTO,
  type MetricResolveRequest,
  type MetricsListParams,
  type MetricUpdateDTO,
  metricsAPI,
  type SubMetricDTO,
} from './endpoints/metrics';
export {
  type RunComparisonRequest,
  type RunComparisonResponse,
  type RunDataParams,
  type RunsListParams,
  runsAPI,
} from './endpoints/runs';
export {
  type AssayResultsListParams,
  assayResultsAPI,
  type SamplesListParams,
  samplesAPI,
} from './endpoints/samples';
export * from './errors';
export {
  type ErrorInterceptor,
  interceptors,
  type RequestInterceptor,
  type ResponseInterceptor,
  setupDefaultInterceptors,
} from './interceptors';
export * from './types';
