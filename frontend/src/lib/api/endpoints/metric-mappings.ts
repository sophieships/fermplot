import type { components, paths } from '../generated/openapi';
import { openapiRequest } from '../openapi-client';

export type MetricMapping = components['schemas']['MetricMappingRead'];
type MetricMappingListQuery = NonNullable<
  paths['/api/runs/{run_id}/metric-mappings']['get']['parameters']['query']
>;
type MappingConfirmationState = MetricMappingListQuery['confirmation_state'];
type MappingResolutionMethod = NonNullable<MetricMappingListQuery['resolution_method']>;

/** Only what is sent is changed. `confirm` is rejected unless the mapping ends up with a metric. */
interface MetricMappingUpdateBody {
  measurement_type_code?: string;
  unit_id?: string;
  unit_symbol?: string;
  clear_unit?: boolean;
  dismiss?: boolean;
  confirm?: boolean;
}

interface MetricMappingListParams {
  confirmation_state?: MappingConfirmationState;
  resolution_method?: MappingResolutionMethod;
  limit?: number;
  offset?: number;
}

export const metricMappingsAPI = {
  listForRun: (runId: string, params?: MetricMappingListParams) =>
    openapiRequest('get', '/api/runs/{run_id}/metric-mappings', {
      params: { path: { run_id: runId }, query: params },
    }),

  update: (mappingId: string, body: MetricMappingUpdateBody, key: string) =>
    openapiRequest('patch', '/api/metric-mappings/{mapping_id}', {
      body,
      params: { path: { mapping_id: mappingId }, header: { 'Idempotency-Key': key } },
    }),

  confirm: (mappingId: string, key: string) =>
    openapiRequest('post', '/api/metric-mappings/{mapping_id}/confirm', {
      params: { path: { mapping_id: mappingId }, header: { 'Idempotency-Key': key } },
    }),
};
