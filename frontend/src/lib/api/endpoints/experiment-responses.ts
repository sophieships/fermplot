import {
  type ResponseBatch,
  type ResponsePage,
  ResponsePageSchema,
} from '@/lib/validation/experiment-responses.schema';
import { ExperimentReceiptSchema } from '@/lib/validation/experiments.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';
import { readVersionedPage } from './experiment-design';

export type ResponsePageParams = { offset?: number; limit?: number; include_retired?: boolean };

export const experimentResponsesAPI = {
  list: (id: string, params: ResponsePageParams = {}, config: RequestConfig = {}) =>
    readVersionedPage<ResponsePage>(id, 'responses', ResponsePageSchema, { ...config, params }),
  save: (id: string, body: ResponseBatch, key: string, etag: string, config: RequestConfig = {}) =>
    apiClient
      .put(`/experiments/${encodeURIComponent(id)}/responses`, body, {
        ...config,
        headers: { 'Idempotency-Key': key, 'If-Match': etag },
        schema: ExperimentReceiptSchema,
      })
      .then((value) => ExperimentReceiptSchema.parse(value)),
};
