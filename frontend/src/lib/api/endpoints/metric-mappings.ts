import { z } from 'zod';
import { DataRevisionSchema } from '@/lib/validation/common.schema';
import {
  type MappingConfirmationState,
  type MappingResolutionMethod,
  type MetricMapping,
  type MetricMappingListResponse,
  MetricMappingListResponseSchema,
  MetricMappingSchema,
} from '@/lib/validation/metric-mappings.schema';
import { apiClient } from '../client';

/** Only what is sent is changed. `confirm` is rejected unless the mapping ends up with a metric. */
interface MetricMappingUpdateBody {
  measurement_type_code?: string;
  unit_symbol?: string;
  clear_unit?: boolean;
  confirm?: boolean;
}

interface MetricMappingListParams {
  confirmation_state?: MappingConfirmationState;
  resolution_method?: MappingResolutionMethod;
  limit?: number;
  offset?: number;
}

export const UnitReviewPreviewSchema = z.object({
  manifest_digest: z.string().regex(/^[0-9a-f]{64}$/),
  observation_count: z.number().int().min(1).max(1000),
  sources: z.array(z.string()).min(1).max(1000),
});

const UnitReviewAvailabilitySchema = z.object({ metric_ids: z.array(z.string().uuid()) });

export const metricMappingsAPI = {
  listUnitlessReviewable: (runId: string) =>
    apiClient.get<z.infer<typeof UnitReviewAvailabilitySchema>>(
      `/runs/${encodeURIComponent(runId)}/dimensionless-review`,
      {
        schema: UnitReviewAvailabilitySchema,
      }
    ),

  previewUnitless: (runId: string, metricId: string) =>
    apiClient.get<z.infer<typeof UnitReviewPreviewSchema>>(
      `/runs/${encodeURIComponent(runId)}/dimensionless-review/${encodeURIComponent(metricId)}`,
      {
        schema: UnitReviewPreviewSchema,
      }
    ),

  confirmUnitless: (runId: string, metricId: string, manifestDigest: string) =>
    apiClient.post<{
      data_revision: z.infer<typeof DataRevisionSchema>;
      changed_observations: number;
    }>(
      `/runs/${encodeURIComponent(runId)}/dimensionless-review/${encodeURIComponent(metricId)}`,
      { manifest_digest: manifestDigest, dimensionless: true },
      {
        retry: { times: 1 },
        schema: z.object({
          data_revision: DataRevisionSchema,
          changed_observations: z.number().int().positive(),
        }),
      }
    ),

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
