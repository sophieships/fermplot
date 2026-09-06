import {
  type ScreeningBatch,
  ScreeningBatchSchema,
  type ScreeningCommitRequest,
  ScreeningCommitRequestSchema,
  type ScreeningPreview,
  ScreeningPreviewSchema,
  type ScreeningResult,
  ScreeningResultSchema,
} from '@/lib/validation/screening.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const screeningImportsAPI = {
  // Multipart: the reviewed bytes plus the mapping JSON. Previewing the same file and
  // mapping again revalidates the existing batch rather than retaining a second copy.
  preview: (experimentId: string, formData: FormData, config: RequestConfig = {}) =>
    apiClient.upload<ScreeningPreview>(
      `/experiments/${encodeURIComponent(experimentId)}/imports/preview`,
      formData,
      { ...config, schema: ScreeningPreviewSchema }
    ),

  // The expected revisions travel in the body, not in `If-Match`: the server builds the
  // precondition from `expected_record_revision` itself.
  commit: (
    batchId: string,
    body: ScreeningCommitRequest,
    key: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<ScreeningBatch>(
      `/imports/${encodeURIComponent(batchId)}/commit`,
      ScreeningCommitRequestSchema.parse(body),
      { ...config, headers: { 'Idempotency-Key': key }, schema: ScreeningBatchSchema }
    ),

  batch: (batchId: string, config: RequestConfig = {}) =>
    apiClient.get<ScreeningBatch>(`/imports/${encodeURIComponent(batchId)}`, {
      ...config,
      cache: 'no-store',
      schema: ScreeningBatchSchema,
    }),

  result: (batchId: string, config: RequestConfig = {}) =>
    apiClient.get<ScreeningResult>(`/imports/${encodeURIComponent(batchId)}/result`, {
      ...config,
      cache: 'no-store',
      schema: ScreeningResultSchema,
    }),
};
