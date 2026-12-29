import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import { sessionStore } from '@/__tests__/session-storage';
import type { SourceFileBatchBody } from '@/lib/validation/source-file-batches.schema';
import BatchView from '../batch-view';
import {
  approvedRevision,
  batchRead,
  ELAPSED,
  fileId,
  PROFILE,
  profileRead,
  RECEIPT,
  REVISION,
  RUN,
  run,
  staged,
} from './batch-fixtures';

export const PROFILE_ROUTE = '/api/source-profiles/{profile_id}';
export const REVISION_ROUTE = '/api/source-profiles/{profile_id}/revisions/{revision_id}';
export const STAGED_FILES = '/api/source-files';
export const PLAN = '/api/source-file-batches';
export const INGEST = '/api/source-file-batches/{batch_id}/ingest';
export const READ_BATCH = '/api/source-file-batches/{batch_id}';

/** A profile whose approved revision reads elapsed times, and a batch the server accepts. */
export function stubBatchApi(): ApiFetchStub {
  sessionStore();
  const api = stubApiFetch();
  api.on('get', PROFILE_ROUTE, profileRead());
  api.on('get', REVISION_ROUTE, approvedRevision(ELAPSED));
  api.on('get', STAGED_FILES, staged([]));
  api.on('get', '/api/runs', {
    runs: [run(RUN, 'F1'), run(fileId(90), 'F3'), run(fileId(91), 'F3')],
    total: 3,
    limit: 200,
    offset: 0,
  });
  api.on('get', '/api/experiments', { experiments: [], total: 0, limit: 200, offset: 0 });
  api.on('post', PLAN, RECEIPT);
  api.on('post', INGEST, batchRead());
  api.on('get', READ_BATCH, batchRead());
  return api;
}

export function openBatch(batchId: string | null = null) {
  const batch = batchId ? `&batch=${batchId}` : '';
  return renderAt(
    `/data-library/source-profiles/${PROFILE}/batch?revision=${REVISION}${batch}`,
    <BatchView profileId={PROFILE} revisionId={REVISION} batchId={batchId} />,
    { wrapper: testQueryWrapper() }
  );
}

/** Each plan sent, as its body and replay key. */
export const plans = (api: ApiFetchStub) =>
  api
    .requestsTo('post', PLAN)
    .map((request) => ({
      body: request.body as SourceFileBatchBody,
      key: request.headers.get('Idempotency-Key'),
    }));
