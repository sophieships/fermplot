import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import {
  previewAccounting,
  previewOf,
  STAGED_ID,
  stagedReceipt,
  workbookInspection,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { sourceFilesAPI } from '../source-files';
import { sourceProfilesAPI } from '../source-profiles';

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

it('encodes the file and table choice and keeps fields added to an inspection', async () => {
  mockFetch.mockResolvedValueOnce(
    jsonResponse({ ...workbookInspection, service_note: 'new inspection field' })
  );

  const inspection = await sourceFilesAPI.inspect(
    'staged/id',
    { sheet: 'Vessel + 1', headerRow: 8 },
    { workspaceId: 'workspace-a', params: { extra: 'discarded' } }
  );

  expect(mockFetch.mock.lastCall?.[0]).toBe(
    'http://localhost:3100/api/source-files/staged%2Fid/inspection?sheet=Vessel+%2B+1&header_row=8'
  );
  expect(new Headers(mockFetch.mock.lastCall?.[1]?.headers).get('X-Workspace-ID')).toBe(
    'workspace-a'
  );
  expect(inspection).toMatchObject({
    header_row: 8,
    container: { kind: 'workbook', sheet: 'Vessel 1' },
    service_note: 'new inspection field',
  });
});

it('keeps the unread rows in file order with their sampled cells', async () => {
  mockFetch.mockResolvedValueOnce(
    jsonResponse(
      previewOf({
        accounting: previewAccounting({
          rows_unread: 2,
          unread_row_numbers: [5, 8],
          unread_sample: [
            { row: 5, cells: ['BC12_Feed', '400'] },
            { row: 8, cells: ['BC12_Feed', '410'] },
          ],
        }),
      })
    )
  );

  const preview = await sourceFilesAPI.preview(STAGED_ID, {
    layout_profile: {},
    channels: {},
    timezone: 'UTC',
  });

  expect(preview.accounting?.unread_sample.map(({ row, cells }) => [row, cells[1]])).toEqual([
    [5, '400'],
    [8, '410'],
  ]);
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

it('sends the revision precondition and exposes the server refusal', async () => {
  mockFetch.mockResolvedValueOnce(
    jsonResponse(
      { detail: { code: 'precondition_failed', message: 'The profile changed.' } },
      { status: 412, statusText: 'Precondition Failed' }
    )
  );

  await expect(
    sourceProfilesAPI.propose(
      'profile/id',
      { source_file_id: STAGED_ID, layout: {}, channels: {}, timezone: null },
      '"source_profile:profile/id:4"',
      'propose-request',
      { headers: { 'Content-Type': 'application/x-www-form-urlencoded' } }
    )
  ).rejects.toMatchObject({
    name: 'APIError',
    message: 'API Error: 412 Precondition Failed',
    body: { detail: { code: 'precondition_failed', message: 'The profile changed.' } },
  });
  const [url, request] = mockFetch.mock.lastCall ?? [];
  expect(url).toBe('http://localhost:3100/api/source-profiles/profile%2Fid/revisions');
  expect(request?.body).toBe(
    '{"source_file_id":"11111111-1111-4111-8111-111111111111","layout":{},"channels":{},"timezone":null}'
  );
  const headers = new Headers(request?.headers);
  expect(headers.get('Content-Type')).toBe('application/json');
  expect(headers.get('If-Match')).toBe('"source_profile:profile/id:4"');
  expect(headers.get('Idempotency-Key')).toBe('propose-request');
});
