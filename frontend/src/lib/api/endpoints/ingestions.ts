import {
  type IngestionJobListResponse,
  IngestionJobListResponseSchema,
} from '@/lib/validation/ingestion.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export interface IngestionsListParams {
  /** ISO-8601 lower bound on `created_at`. */
  since?: string;
  status?: string;
  limit?: number;
  offset?: number;
}

export const ingestionsAPI = {
  list: (params?: IngestionsListParams, config: RequestConfig = {}) =>
    apiClient.get<IngestionJobListResponse>('/ingestions', {
      ...config,
      params: params ? { ...params } : undefined,
      schema: IngestionJobListResponseSchema,
    }),
};
