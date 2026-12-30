import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import {
  previewAccounting,
  previewOf,
  STAGED_ID,
  stagedReceipt,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { sourceFilesAPI } from '../source-files';

const mockFetch = vi.fn<typeof fetch>();

beforeEach(() => {
  mockFetch.mockReset();
  vi.stubGlobal('fetch', mockFetch);
});
afterEach(() => vi.unstubAllGlobals());

it('replays source-file staging with the same file and key and keeps new receipt fields', async () => {
  const receipt = stagedReceipt();
  mockFetch
    .mockResolvedValueOnce(jsonResponse({ detail: 'Unavailable' }, { status: 503 }))
    .mockResolvedValueOnce(
      jsonResponse(
        {
          ...receipt,
          result: { ...receipt.result, retained: true },
        },
        { status: 201 }
      )
    );

  const file = new File(['Time,OD\n0,1\n'], 'run.csv', { type: 'text/csv' });
  const result = await sourceFilesAPI.stage(file, 'stage-key', {
    headers: new Headers({ 'Idempotency-Key': 'old-key', 'X-Trace': 'stage-trace' }),
    retry: { times: 2, delay: 0 },
    workspaceId: 'workspace-a',
  });

  expect(mockFetch).toHaveBeenCalledTimes(2);
  for (const [url, request] of mockFetch.mock.calls) {
    expect(url).toBe('http://localhost:3100/api/source-files');
    expect(request?.method).toBe('POST');
    const headers = new Headers(request?.headers);
    expect(headers.get('Idempotency-Key')).toBe('stage-key');
    expect(headers.get('X-Workspace-ID')).toBe('workspace-a');
    expect(headers.get('X-Trace')).toBe('stage-trace');
    expect(headers.has('Content-Type')).toBe(false);
    const body = request?.body;
    expect(body instanceof FormData && body.get('file')).toBe(file);
  }
  expect(result).toMatchObject({
    result: { id: '11111111-1111-4111-8111-111111111111', retained: true },
  });
});

it.each([
  ['a receipt from a different operation', { operation: 'source_files.delete' }],
  ['a timestamp without an offset', { committed_at: '2026-11-15T10:00:00' }],
  ['an unrecognized result kind', { result: { kind: 'other', id: STAGED_ID } }],
])('refuses %s after staging a file', async (_, patch) => {
  mockFetch.mockResolvedValueOnce(jsonResponse({ ...stagedReceipt(), ...patch }, { status: 201 }));

  await expect(
    sourceFilesAPI.stage(new File(['data'], 'run.csv'), 'stage-key')
  ).rejects.toMatchObject({
    name: 'ValidationError',
  });
});

it.each([
  ['a repeated row', [5, 5]],
  ['rows out of file order', [8, 5]],
])('refuses unread sample rows with %s', async (_, rows) => {
  mockFetch.mockResolvedValueOnce(
    jsonResponse(
      previewOf({
        accounting: previewAccounting({
          unread_sample: rows.map((row) => ({ row, cells: ['BC12_Feed', '400'] })),
        }),
      })
    )
  );

  await expect(
    sourceFilesAPI.preview(STAGED_ID, { layout_profile: {}, channels: {}, timezone: null })
  ).rejects.toMatchObject({ name: 'ValidationError', message: 'Response validation failed' });
});
