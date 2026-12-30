import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { ingestionsAPI } from '../ingestions';
import { ingestionJob, ingestionResult } from './ingestion-fixtures';

const mockFetch = vi.fn<typeof fetch>();

beforeEach(() => {
  mockFetch.mockReset();
  vi.stubGlobal('fetch', mockFetch);
});
afterEach(() => vi.unstubAllGlobals());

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
