import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { ValidationError } from '../../errors';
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

it('posts change_reason on reprocess and rejects other without a note', async () => {
  mockFetch.mockResolvedValueOnce(
    jsonResponse({
      id: 'job-2',
      data_source_id: 'ds-1',
      run_id: 'run-1',
      status: 'pending',
      current_step: null,
      created_at: '2026-10-28T00:00:00Z',
      completed_at: null,
    })
  );

  await ingestionsAPI.reprocess(
    'ds-1',
    { change_reason: 'other', change_reason_note: '  Re-check unit scaling  ' },
    'ui-reprocess-key'
  );

  expect(mockFetch).toHaveBeenCalledWith(
    'http://localhost:3100/api/ingestions/ds-1/reprocess',
    expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({
        change_reason: 'other',
        change_reason_note: 'Re-check unit scaling',
      }),
    })
  );
  expect(() =>
    ingestionsAPI.reprocess('ds-1', { change_reason: 'other' }, 'ui-reprocess-key')
  ).toThrow(ValidationError);
});
