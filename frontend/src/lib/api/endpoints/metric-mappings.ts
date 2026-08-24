import {
  type MappingConfirmationState,
  type MappingResolutionMethod,
  type MetricMapping,
  type MetricMappingListResponse,
  MetricMappingListResponseSchema,
  MetricMappingSchema,
} from '@/lib/validation/metric-mappings.schema';
import { apiClient } from '../client';

/**
 * Body of PATCH /metric-mappings/{id}.
 *
 * Every field is optional and only what is sent is changed. Assigning a metric flips the
 * mapping's resolution_method to "manual" server-side, and `confirm` on the same request
 * is rejected unless the mapping ends up with a metric -- so the two travel together.
 */
export interface MetricMappingUpdateBody {
  measurement_type_code?: string;
  unit_symbol?: string;
  clear_unit?: boolean;
  confirm?: boolean;
}

export interface MetricMappingListParams {
  confirmation_state?: MappingConfirmationState;
  resolution_method?: MappingResolutionMethod;
  limit?: number;
  offset?: number;
}

export const metricMappingsAPI = {
  listForRun: (runId: string, params?: MetricMappingListParams) =>
    apiClient.get<MetricMappingListResponse>(`/runs/${encodeURIComponent(runId)}/metric-mappings`, {
      params: params as Record<string, string | number | boolean>,
      schema: MetricMappingListResponseSchema,
    }),

  listForDataSource: (dataSourceId: string, params?: MetricMappingListParams) =>
    apiClient.get<MetricMappingListResponse>(
      `/data-sources/${encodeURIComponent(dataSourceId)}/metric-mappings`,
      {
        params: params as Record<string, string | number | boolean>,
        schema: MetricMappingListResponseSchema,
      }
    ),

  update: (mappingId: string, body: MetricMappingUpdateBody) =>
    apiClient.patch<MetricMapping>(`/metric-mappings/${encodeURIComponent(mappingId)}`, body, {
      schema: MetricMappingSchema,
    }),

  confirm: (mappingId: string) =>
    apiClient.post<MetricMapping>(
      `/metric-mappings/${encodeURIComponent(mappingId)}/confirm`,
      null,
      { schema: MetricMappingSchema }
    ),
};
