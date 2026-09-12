import {
  RefreshRequestSchema,
  ResponseHistorySchema,
  ResponseDiffSchema,
  type RefreshRequest,
  type ResponseHistory,
  type ResponseDiff,
} from '@/lib/validation/response-history.schema';
import {
  type JobCommandReceipt,
  JobCommandReceiptSchema,
  type RecomputeRequest,
  RecomputeRequestSchema,
  type ResponseBatch,
  type ResponseJob,
  type ResponseJobPage,
  ResponseJobPageSchema,
  ResponseJobSchema,
  type ResponseJobState,
  type ResponsePage,
  ResponsePageSchema,
} from '@/lib/validation/experiment-responses.schema';
import { ExperimentReceiptSchema } from '@/lib/validation/experiments.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';
import { readVersionedPage } from './experiment-design';

export type ResponsePageParams = { offset?: number; limit?: number; include_retired?: boolean };
export type JobPageParams = {
  offset: number;
  limit: number;
  batch_id?: string;
  state?: ResponseJobState;
};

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
  recompute: (
    id: string,
    body: RecomputeRequest,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<JobCommandReceipt>(
      `/experiments/${encodeURIComponent(id)}/responses/recompute`,
      RecomputeRequestSchema.parse(body),
      {
        ...config,
        headers: { 'Idempotency-Key': key, 'If-Match': etag },
        schema: JobCommandReceiptSchema,
      }
    ),
  refresh: (
    id: string,
    body: RefreshRequest,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<JobCommandReceipt>(
      `/experiments/${encodeURIComponent(id)}/responses/refresh`,
      RefreshRequestSchema.parse(body),
      {
        ...config,
        headers: { 'Idempotency-Key': key, 'If-Match': etag },
        schema: JobCommandReceiptSchema,
      }
    ),
  history: (
    id: string,
    responseId: string,
    runId: string,
    offset: number,
    config: RequestConfig = {}
  ) =>
    apiClient.get<ResponseHistory>(
      `/experiments/${encodeURIComponent(id)}/responses/${encodeURIComponent(responseId)}/history`,
      {
        ...config,
        cache: 'no-store',
        params: { run_id: runId, limit: 20, offset },
        schema: ResponseHistorySchema,
      }
    ),
  diff: (
    id: string,
    responseId: string,
    runId: string,
    from: string,
    to: string,
    config: RequestConfig = {}
  ) =>
    apiClient.get<ResponseDiff>(
      `/experiments/${encodeURIComponent(id)}/responses/${encodeURIComponent(responseId)}/diff`,
      {
        ...config,
        cache: 'no-store',
        params: { run_id: runId, from_execution_id: from, to_execution_id: to },
        schema: ResponseDiffSchema,
      }
    ),
  jobs: (id: string, params: JobPageParams, config: RequestConfig = {}) =>
    apiClient.get<ResponseJobPage>(`/experiments/${encodeURIComponent(id)}/response-jobs`, {
      ...config,
      cache: 'no-store',
      params,
      schema: ResponseJobPageSchema,
    }),
  job: (jobId: string, config: RequestConfig = {}) =>
    apiClient.get<ResponseJob>(`/response-jobs/${encodeURIComponent(jobId)}`, {
      ...config,
      cache: 'no-store',
      schema: ResponseJobSchema,
    }),
  cancelJob: (jobId: string, key: string, etag: string, config: RequestConfig = {}) =>
    apiClient.post<JobCommandReceipt>(
      `/response-jobs/${encodeURIComponent(jobId)}/cancel`,
      {},
      {
        ...config,
        headers: { 'Idempotency-Key': key, 'If-Match': etag },
        schema: JobCommandReceiptSchema,
      }
    ),
};
