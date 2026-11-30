import {
  type ExecutionBindingBatch,
  ExecutionBindingBatchSchema,
  type ExecutionUnassign,
  ExecutionUnassignSchema,
} from '@/lib/validation/experiment-membership.schema';
import {
  type ExperimentReceipt,
  ExperimentReceiptSchema,
} from '@/lib/validation/experiments.schema';
import { apiClient } from '../client';
import type { RequestConfig } from '../types';

export const experimentMembershipAPI = {
  bind: (
    id: string,
    body: ExecutionBindingBatch,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<ExperimentReceipt>(
      `/experiments/${encodeURIComponent(id)}/runs`,
      ExecutionBindingBatchSchema.parse(body),
      {
        ...config,
        headers: { 'Idempotency-Key': key, 'If-Match': etag },
        schema: ExperimentReceiptSchema,
      }
    ),
  unassign: (
    id: string,
    runId: string,
    body: ExecutionUnassign,
    key: string,
    etag: string,
    config: RequestConfig = {}
  ) =>
    apiClient.post<ExperimentReceipt>(
      `/experiments/${encodeURIComponent(id)}/runs/${encodeURIComponent(runId)}/unassign`,
      ExecutionUnassignSchema.parse(body),
      {
        ...config,
        headers: { 'Idempotency-Key': key, 'If-Match': etag },
        schema: ExperimentReceiptSchema,
      }
    ),
};
