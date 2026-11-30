import {
  type IngestionAcceptedResponse,
  IngestionAcceptedResponseSchema,
  type IngestionJobDetail,
  IngestionJobDetailSchema,
  type IngestionJobKind,
  type IngestionJobListResponse,
  IngestionJobListResponseSchema,
  type IngestionJobOrigin,
  type RunIngestionHistoryResponse,
  RunIngestionHistoryResponseSchema,
} from '@/lib/validation/ingestion.schema';
import type { IngestionJobStatus } from '@/lib/validation/ingestion-status.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

interface IngestionsListParams {
  since?: string;
  status?: readonly IngestionJobStatus[];
  origin?: IngestionJobOrigin;
  started_by_me?: boolean;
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
  listForRun: (
    runId: string,
    params: { status?: readonly IngestionJobStatus[]; kind?: IngestionJobKind } = {},
    config: RequestConfig = {}
  ) =>
    apiClient.get<RunIngestionHistoryResponse>(`/runs/${runId}/ingestions`, {
      ...config,
      params,
      schema: RunIngestionHistoryResponseSchema,
    }),
  get: (jobId: string, config: RequestConfig = {}) =>
    apiClient.get<IngestionJobDetail>(`/ingestions/${jobId}`, {
      ...config,
      schema: IngestionJobDetailSchema,
    }),
  retry: (jobId: string, key: string) =>
    apiClient.post<IngestionAcceptedResponse>(`/ingestions/${jobId}/retry`, null, {
      headers: { 'Idempotency-Key': key },
      schema: IngestionAcceptedResponseSchema,
    }),
  reprocess: (dataSourceId: string, key: string) =>
    apiClient.post<IngestionAcceptedResponse>(`/ingestions/${dataSourceId}/reprocess`, null, {
      headers: { 'Idempotency-Key': key },
      schema: IngestionAcceptedResponseSchema,
    }),
};
