import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { APIError, NetworkError, UnsentRequestError } from '@/lib/api/errors';
import { usePlainUpload } from '../hooks/use-plain-upload';

const plain = vi.hoisted(() => vi.fn());
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({
      uploadAPI: { plain },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/upload')>
);

const accepted = {
  file_id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa',
  data_source_id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
  run_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  filename: 'data.csv',
  status: 'pending',
  job_id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
  is_duplicate: false,
};

function renderPlainUpload() {
  const client = createTestQueryClient();
  return renderHook(() => usePlainUpload(), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

function sentKeys(): string[] {
  return plain.mock.calls.map((call) => call[1] as string);
}

beforeEach(() => {
  vi.clearAllMocks();
});

it.each([
  ['unconfirmed', new NetworkError('connection lost')],
  ['unsent', new UnsentRequestError('offline', null)],
])('retries an %s upload of the same file under its key', async (_case, failure) => {
  const file = new File(['a,b\n1,2'], 'data.csv', { type: 'text/csv' });
  plain.mockRejectedValueOnce(failure).mockResolvedValueOnce(accepted);
  const { result } = renderPlainUpload();

  await act(async () => {
    expect(await result.current.upload(file, 'timeseries', 'UTC')).toBeNull();
  });
  expect(result.current.error).toMatch(/^Failed to upload data\.csv: /);
  await act(async () => {
    expect(await result.current.upload(file, 'timeseries', 'UTC')).toEqual(accepted);
  });

  const [first, retry] = sentKeys();
  expect(retry).toBe(first);
  expect((plain.mock.calls[1][0] as FormData).get('file')).toBe(file);
  expect(result.current.error).toBeNull();
});

it('sends a new key for a changed request or after a refusal', async () => {
  const file = new File(['a,b\n1,2'], 'data.csv', { type: 'text/csv' });
  plain
    .mockRejectedValueOnce(new NetworkError('connection lost'))
    .mockRejectedValueOnce(new APIError(409, 'Conflict', { detail: { code: 'upload_too_large' } }))
    .mockResolvedValueOnce(accepted);
  const { result } = renderPlainUpload();

  for (const timezone of ['UTC', 'Europe/Paris', 'Europe/Paris']) {
    await act(async () => {
      await result.current.upload(file, 'timeseries', timezone);
    });
  }

  expect(new Set(sentKeys()).size).toBe(3);
});

it('promotes a staged file under a profile revision without resending its bytes', async () => {
  const file = new File(['Timestamp;pH'], 'export.csv');
  const revisionId = 'ffffffff-ffff-4fff-8fff-ffffffffffff';
  plain.mockResolvedValueOnce(accepted);
  const { result } = renderPlainUpload();

  await act(async () => {
    await result.current.promote(
      file,
      'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
      revisionId,
      'assay',
      ''
    );
  });

  const formData = plain.mock.calls[0][0] as FormData;
  expect(formData.get('file')).toBeNull();
  expect(formData.get('staged_file_id')).toBe('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee');
  expect(formData.get('source_profile_revision_id')).toBe(revisionId);
  expect(formData.has('layout_profile')).toBe(false);
  expect(formData.get('file_kind')).toBe('assay');
  expect(formData.has('timezone')).toBe(false);
});
