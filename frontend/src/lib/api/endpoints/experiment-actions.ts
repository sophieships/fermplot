import type { z } from 'zod';
import { experimentEtag } from '@/lib/api/entity-tag';
import {
  COMPLETION_PIN_PAGE_SIZE,
  CompletionDocumentsSchema,
  type ExecutionMoveBatch,
  type ExperimentDuplicate,
  type ExperimentTransition,
  type ReferenceRunAdd,
} from '@/lib/validation/experiment-actions.schema';
import { apiClient } from '../client';
import { ValidationError } from '../errors';
import { openapiConditional, openapiRequest } from '../openapi-client';
import type { RequestConfig } from '../types';
import { requireVersionedPage } from './experiment-design';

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

function parseCompletionDocuments<T extends { context: unknown; response_manifest: unknown }>(
  value: T
): Omit<T, 'context' | 'response_manifest'> & z.output<typeof CompletionDocumentsSchema> {
  const parsed = CompletionDocumentsSchema.safeParse(value);
  if (!parsed.success) throw new ValidationError('Response validation failed', parsed.error);
  return { ...value, ...parsed.data };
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
  snapshot: (id: string, snapshotId: string, pinOffset: number, config: RequestConfig = {}) =>
    openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}',
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: id, snapshot_id: snapshotId },
          query: { pin_limit: COMPLETION_PIN_PAGE_SIZE, pin_offset: pinOffset },
        },
      },
      { ...config, params: undefined }
    ).then(parseCompletionDocuments),
  move: (body: ExecutionMoveBatch, key: string, config: RequestConfig = {}) =>
    openapiRequest(
      'post',
      '/api/experiments/move-runs',
      { body, params: { header: { 'Idempotency-Key': key } }, cache: 'no-store' },
      { ...config, headers: undefined }
    ),
  export: async (id: string, params: ExperimentExportParams, config: RequestConfig = {}) => {
    const value = await openapiRequest(
      'get',
      '/api/experiments/{experiment_id}/export',
      {
        cache: 'no-store',
        params: {
          path: { experiment_id: id },
          query: { ...params, format: 'json', unit_ids: params.unit_ids?.slice() },
        },
      },
      { ...config, params: undefined }
    );
    if (!value || typeof value !== 'object' || value.representation !== 'experiment_design') {
      throw new ValidationError('Response validation failed', null);
    }
    return parseCompletionDocuments(value);
  },
  exportCsv: (id: string, params: ExperimentExportParams, config: RequestConfig = {}) =>
    apiClient.getBlob(`/experiments/${encodeURIComponent(id)}/export`, {
      ...config,
      cache: 'no-store',
      params: { ...params, format: 'csv' },
    }),
};
