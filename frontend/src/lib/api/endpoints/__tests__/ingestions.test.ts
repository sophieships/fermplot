import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import type { IngestionJobListResponse } from '../ingestions';
import { ingestionsAPI } from '../ingestions';
import { ingestionJob, ingestionResult } from './ingestion-fixtures';

const mockFetch = vi.fn<typeof fetch>();

beforeEach(() => {
  mockFetch.mockReset();
  vi.stubGlobal('fetch', mockFetch);
});
afterEach(() => vi.unstubAllGlobals());

it('sends repeated ingestion filters and keeps a false starter filter', async () => {
  const page: IngestionJobListResponse = {
    jobs: [],
    total: 0,
    limit: 25,
    offset: 0,
    has_more: false,
  };
  mockFetch.mockResolvedValueOnce(jsonResponse(page));

  await ingestionsAPI.list({
    status: ['pending', 'running'],
    origin: 'upload',
    started_by_me: false,
  });

  expect(mockFetch.mock.lastCall?.[0]).toBe(
    'http://localhost:3100/api/ingestions?status=pending&status=running&origin=upload&started_by_me=false'
  );
});

it('fills the job detail and result defaults for responses that omit them', async () => {
  const job = ingestionJob({ status: 'completed' });
  const result = ingestionResult({ rows_processed: 42 });
  mockFetch.mockResolvedValueOnce(
    jsonResponse({
      ...job,
      step_details: undefined,
      retry_allowed: undefined,
      result: {
        ...result,
        skipped_measurements: undefined,
        warnings: undefined,
        resolution_status: { ...result.resolution_status, unresolved: undefined },
      },
    })
  );

  const detail = await ingestionsAPI.get('job-1');

  expect(detail.step_details).toEqual({});
  expect(detail.retry_allowed).toBe(false);
  expect(detail.result).toMatchObject({
    rows_processed: 42,
    skipped_measurements: [],
    warnings: [],
    resolution_status: { unresolved: [] },
  });
});
