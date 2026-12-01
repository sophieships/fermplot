import type { z } from 'zod';
import { experimentEtag } from '@/lib/api/entity-tag';
import {
  COMPLETION_PIN_PAGE_SIZE,
  CompletionDocumentsSchema,
  type ExecutionMoveBatch,
  type ExperimentDuplicate,
  ExperimentExportSchema,
  type ExperimentTransition,
  type ReferenceRunAdd,
} from '@/lib/validation/experiment-actions.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import type { components } from '../generated/openapi';
import { openapiConditional, openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';
import { requireVersionedPage } from './experiment-design';

type Schemas = components['schemas'];
type CompletionDocuments = Pick<
  z.output<typeof CompletionDocumentsSchema>,
  'context' | 'response_manifest'
>;
export type ReferenceRun = Schemas['ReferenceRunRead'];
export type CompletionSnapshotDetail = Omit<
  Schemas['CompletionSnapshotDetail'],
  keyof CompletionDocuments
> &
  CompletionDocuments;
export type CompletionScalarPin = Schemas['CompletionScalarPinRead'];
export type CompletionScalarPinPage = Schemas['CompletionScalarPinPage'];
export type ExperimentActionReceipt =
  | Schemas['CommandReceiptRead']
  | Schemas['MoveCommandReceiptRead'];

export type ExperimentExportParams = {
  limit?: number;
  offset?: number;
  unit_ids?: readonly string[];
  include_retired?: boolean;
  completion_snapshot_id?: string;
};

function commandParams(id: string, key: string, revision: string) {
  return {
    path: { experiment_id: id },
    header: {
      'Idempotency-Key': key,
      'If-Match': experimentEtag({ id, record_revision: revision }),
    },
  };
}

async function readDocument<T>(response: Promise<unknown>, schema: z.ZodType): Promise<T> {
  const document = await response;
  if (document === null) {
    throw new ValidationError('Response validation failed', schema.safeParse(document).error);
  }
  return document as T;
}

export const experimentActionsAPI = {
  transition: (
    id: string,
    body: ExperimentTransition,
    key: string,
    revision: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/transitions',
      { body, params: commandParams(id, key, revision), cache: 'no-store' },
      { ...config, headers: undefined }
    ),
  duplicate: (
    id: string,
    body: ExperimentDuplicate,
    key: string,
    revision: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/duplicate',
      { body, params: commandParams(id, key, revision), cache: 'no-store' },
      { ...config, headers: undefined }
    ),
  references: async (
    id: string,
    offset: number,
    includeRemoved = false,
    config: RequestConfig = {}
  ) =>
    requireVersionedPage(
      id,
      await openapiConditional(
        '/api/experiments/{experiment_id}/reference-runs',
        {
          cache: 'no-store',
          params: {
            path: { experiment_id: id },
            query: { offset, limit: 20, include_removed: includeRemoved },
          },
        },
        { ...config, params: undefined }
      ),
      'The experiment response did not include its current revision.'
    ),
  addReference: (
    id: string,
    body: ReferenceRunAdd,
    key: string,
    revision: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/reference-runs',
      { body, params: commandParams(id, key, revision), cache: 'no-store' },
      { ...config, headers: undefined }
    ),
  removeReference: (
    id: string,
    runId: string,
    key: string,
    revision: string,
    config: RequestConfig = {}
  ) =>
    openapiRequest(
      'post',
      '/api/experiments/{experiment_id}/reference-runs/{run_id}/remove',
      {
        body: {},
        params: {
          ...commandParams(id, key, revision),
          path: { experiment_id: id, run_id: runId },
        },
        cache: 'no-store',
      },
      { ...config, headers: undefined }
    ),
  snapshots: (id: string, offset: number, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/completion-snapshots',
      { cache: 'no-store', params: { path: { experiment_id: id }, query: { offset, limit: 20 } } },
      { ...config, params: undefined }
    ),
  snapshot: (id: string, snapshotId: string, pinOffset: number, config: RequestConfig = {}) => {
    const response: Promise<unknown> = openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}',
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: id, snapshot_id: snapshotId },
          query: { pin_limit: COMPLETION_PIN_PAGE_SIZE, pin_offset: pinOffset },
        },
      },
      { ...config, params: undefined, schema: CompletionDocumentsSchema }
    );
    // The stored manifest uses the numeric discriminator enforced by the transport schema.
    return readDocument<CompletionSnapshotDetail>(response, CompletionDocumentsSchema);
  },
  move: (body: ExecutionMoveBatch, key: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/experiments/move-runs',
      { body, params: { header: { 'Idempotency-Key': key } }, cache: 'no-store' },
      { ...config, headers: undefined }
    ),
  export: (id: string, params: ExperimentExportParams, config: RequestConfig = {}) => {
    const response: Promise<unknown> = openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/export',
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: id },
          query: { ...params, format: 'json', unit_ids: params.unit_ids?.slice() },
        },
      },
      { ...config, params: undefined, schema: ExperimentExportSchema }
    );
    return readDocument<z.output<typeof ExperimentExportSchema>>(response, ExperimentExportSchema);
  },
  exportCsv: (id: string, params: ExperimentExportParams, config: RequestConfig = {}) =>
    apiClient.getBlob(`/experiments/${encodeURIComponent(id)}/export`, {
      ...config,
      cache: 'no-store',
      params: { ...params, format: 'csv' },
    }),
};
