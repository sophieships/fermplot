import type { z } from 'zod';
import { experimentEtag } from '@/lib/api/entity-tag';
import {
  COMPLETION_PIN_PAGE_SIZE,
  CompletionSnapshotDetailSchema,
  CompletionSnapshotPageSchema,
  type ExecutionMoveBatch,
  type ExperimentDuplicate,
  ExperimentExportSchema,
  type ExperimentTransition,
  MoveReceiptSchema,
  type ReferenceRunAdd,
  ReferenceRunPageSchema,
} from '@/lib/validation/experiment-actions.schema';
import { ExperimentReceiptSchema } from '@/lib/validation/experiments.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import type { RequestConfig } from '../types';
import type { VersionedDesign } from './experiment-design';

export type ExperimentExportParams = {
  limit?: number;
  offset?: number;
  unit_ids?: readonly string[];
  include_retired?: boolean;
  completion_snapshot_id?: string;
};
function path(id: string, resource: string) {
  return `/experiments/${encodeURIComponent(id)}/${resource}`;
}
async function versioned<T>(
  id: string,
  resource: string,
  schema: z.ZodSchema<T>,
  config: RequestConfig
): Promise<VersionedDesign<T>> {
  const response = await apiClient.getConditional<T>(path(id, resource), {
    ...config,
    cache: 'no-store',
    schema,
  });
  if (
    response.notModified ||
    !response.etag ||
    !new RegExp(`^"experiment:${id}:(0|[1-9][0-9]*)"$`).test(response.etag)
  )
    throw new ValidationError(
      'The experiment response did not include its current revision.',
      null
    );
  return { data: response.data, etag: response.etag };
}
function command(
  id: string,
  resource: string,
  body: object,
  key: string,
  revision: string,
  config: RequestConfig
) {
  return apiClient.post<z.infer<typeof ExperimentReceiptSchema>>(path(id, resource), body, {
    ...config,
    cache: 'no-store',
    schema: ExperimentReceiptSchema,
    headers: {
      'Idempotency-Key': key,
      'If-Match': experimentEtag({ id, record_revision: revision }),
    },
  });
}
export const experimentActionsAPI = {
  transition: (
    id: string,
    body: ExperimentTransition,
    key: string,
    revision: string,
    config: RequestConfig = {}
  ) => command(id, 'transitions', body, key, revision, config),
  duplicate: (
    id: string,
    body: ExperimentDuplicate,
    key: string,
    revision: string,
    config: RequestConfig = {}
  ) => command(id, 'duplicate', body, key, revision, config),
  references: (id: string, offset: number, includeRemoved = false, config: RequestConfig = {}) =>
    versioned(id, 'reference-runs', ReferenceRunPageSchema, {
      ...config,
      params: { offset, limit: 20, include_removed: includeRemoved },
    }),
  addReference: (
    id: string,
    body: ReferenceRunAdd,
    key: string,
    revision: string,
    config: RequestConfig = {}
  ) => command(id, 'reference-runs', body, key, revision, config),
  removeReference: (
    id: string,
    runId: string,
    key: string,
    revision: string,
    config: RequestConfig = {}
  ) => command(id, `reference-runs/${encodeURIComponent(runId)}/remove`, {}, key, revision, config),
  snapshots: (id: string, offset: number, config: RequestConfig = {}) =>
    apiClient.get<z.infer<typeof CompletionSnapshotPageSchema>>(path(id, 'completion-snapshots'), {
      ...config,
      cache: 'no-store',
      params: { offset, limit: 20 },
      schema: CompletionSnapshotPageSchema,
    }),
  snapshot: (id: string, snapshotId: string, pinOffset: number, config: RequestConfig = {}) =>
    apiClient.get<z.infer<typeof CompletionSnapshotDetailSchema>>(
      path(id, `completion-snapshots/${encodeURIComponent(snapshotId)}`),
      {
        ...config,
        cache: 'no-store',
        params: { pin_limit: COMPLETION_PIN_PAGE_SIZE, pin_offset: pinOffset },
        schema: CompletionSnapshotDetailSchema,
      }
    ),
  move: (body: ExecutionMoveBatch, key: string, config: RequestConfig = {}) =>
    apiClient.post<z.infer<typeof MoveReceiptSchema>>('/experiments/move-runs', body, {
      ...config,
      cache: 'no-store',
      schema: MoveReceiptSchema,
      headers: { 'Idempotency-Key': key },
    }),
  export: (id: string, params: ExperimentExportParams, config: RequestConfig = {}) =>
    apiClient.get<z.infer<typeof ExperimentExportSchema>>(path(id, 'export'), {
      ...config,
      cache: 'no-store',
      params: { ...params, format: 'json' },
      schema: ExperimentExportSchema,
    }),
  exportCsv: (id: string, params: ExperimentExportParams, config: RequestConfig = {}) =>
    apiClient.getBlob(path(id, 'export'), {
      ...config,
      cache: 'no-store',
      params: { ...params, format: 'csv' },
    }),
};
