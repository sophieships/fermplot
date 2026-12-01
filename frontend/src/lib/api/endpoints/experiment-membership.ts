import {
  type ExecutionBindingBatch,
  ExecutionBindingBatchSchema,
  type ExecutionUnassign,
  ExecutionUnassignSchema,
} from '@/lib/validation/experiment-membership.schema';
import { openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';

export const experimentMembershipAPI = {
  bind: (
    id: string,
    body: ExecutionBindingBatch,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/runs',
      {
        body: ExecutionBindingBatchSchema.parse(body),
        params: {
          path: { experiment_id: id },
          header: { 'Idempotency-Key': key, 'If-Match': etag },
        },
      },
      { ...config, headers: undefined }
    ),
  unassign: (
    id: string,
    runId: string,
    body: ExecutionUnassign,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/runs/{run_id}/unassign',
      {
        body: ExecutionUnassignSchema.parse(body),
        params: {
          path: { experiment_id: id, run_id: runId },
          header: { 'Idempotency-Key': key, 'If-Match': etag },
        },
      },
      { ...config, headers: undefined }
    ),
};
