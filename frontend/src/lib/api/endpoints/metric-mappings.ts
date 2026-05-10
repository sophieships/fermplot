import {
  type MappingConfirmationState,
  type MappingResolutionMethod,
  type MetricMapping,
  type MetricMappingListResponse,
  MetricMappingListResponseSchema,
  MetricMappingSchema,
} from '@/lib/validation/metric-mappings.schema';
import { apiClient } from '../client';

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

  confirm: (mappingId: string) =>
    apiClient.post<MetricMapping>(
      `/metric-mappings/${encodeURIComponent(mappingId)}/confirm`,
      null,
      { schema: MetricMappingSchema }
    ),
};
