import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { APIError, NetworkError, ValidationError } from '@/lib/api/errors';
import { useDestinationUpload } from '../hooks/use-destination-upload';

const mocks = vi.hoisted(() => ({ toDestination: vi.fn() }));
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({
      uploadAPI: { limits: vi.fn(), toDestination: mocks.toDestination },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/upload')>
);

const file = new File(['a,b\n1,2'], 'data.csv', { type: 'text/csv' });
const parts = {
  file,
  fileKind: 'timeseries' as const,
  timezone: 'UTC',
  destination: {
    experiment_id: 'ffffffff-1111-4222-8333-444444444444',
    unit_id: 'eeeeeeee-1111-4222-8333-444444444444',
  },
  etag: '"experiment:ffffffff-1111-4222-8333-444444444444:3"',
};

const accepted = {
  receipt_id: 'aaaaaaaa-1111-4222-8333-444444444444',
  result_kind: 'ingestion_job',
  job_id: 'cccccccc-1111-4222-8333-444444444444',
  destination: parts.destination,
  expected_record_revision: '3',
  expected_context_revision: '3',
};

beforeEach(() => {
  vi.clearAllMocks();
});

it('refuses a changed request while the first outcome is unresolved', async () => {
  mocks.toDestination.mockRejectedValueOnce(new NetworkError('connection lost'));
  const { result } = renderHook(() => useDestinationUpload({ onDenied: vi.fn() }));

  await act(async () => {
    await result.current.submit(parts);
  });
  expect(result.current.pending?.file).toBe(file);
  const key = result.current.pending?.key;

  await act(async () => {
    await result.current.submit({ ...parts, timezone: 'Europe/Paris' });
  });
  await act(async () => {
    await result.current.submit({ ...parts, file: new File(['a,b\n1,2'], 'data.csv') });
  });

  expect(mocks.toDestination).toHaveBeenCalledTimes(1);
  expect(result.current.pending?.key).toBe(key);

  mocks.toDestination.mockResolvedValueOnce({
    receipt_id: 'aaaaaaaa-1111-4222-8333-444444444444',
    result_kind: 'ingestion_job',
    job_id: 'cccccccc-1111-4222-8333-444444444444',
    destination: parts.destination,
    expected_record_revision: '3',
    expected_context_revision: '3',
  });
  await act(async () => {
    await result.current.submit(parts);
  });

  expect(mocks.toDestination).toHaveBeenCalledTimes(2);
  expect(mocks.toDestination.mock.calls[1][1]).toBe(key);
  expect((mocks.toDestination.mock.calls[1][0] as FormData).get('file')).toBe(file);
  expect(result.current.pending).toBeNull();
  expect(result.current.accepted?.job_id).toBe('cccccccc-1111-4222-8333-444444444444');
});

it('sends once when the same render submits twice before either settles', async () => {
  let reject: (error: Error) => void = () => undefined;
  mocks.toDestination.mockImplementationOnce(
    () =>
      new Promise((_resolve, rejectRequest) => {
        reject = rejectRequest;
      })
  );
  const { result } = renderHook(() => useDestinationUpload({ onDenied: vi.fn() }));
  const submit = result.current.submit;

  let first: Promise<unknown> = Promise.resolve();
  let second: Promise<unknown> = Promise.resolve();
  act(() => {
    first = submit(parts);
    second = submit({ ...parts, timezone: 'Europe/Paris' });
  });

  expect(mocks.toDestination).toHaveBeenCalledTimes(1);
  await expect(second).resolves.toBeNull();
  const key = mocks.toDestination.mock.calls[0][1] as string;

  await act(async () => {
    reject(new NetworkError('connection lost'));
    await first;
  });
  expect(result.current.pending?.key).toBe(key);
  expect(result.current.pending?.file).toBe(file);
  expect(result.current.failure).toEqual({ kind: 'uncertain', reason: 'network' });

  mocks.toDestination.mockResolvedValueOnce(accepted);
  await act(async () => {
    await result.current.retry();
  });

  expect(mocks.toDestination).toHaveBeenCalledTimes(2);
  expect(mocks.toDestination.mock.calls[1][1]).toBe(key);
  expect((mocks.toDestination.mock.calls[1][0] as FormData).get('file')).toBe(file);
  expect(result.current.pending).toBeNull();
  expect(result.current.accepted?.job_id).toBe('cccccccc-1111-4222-8333-444444444444');
});

async function submitFailing(error: Error) {
  mocks.toDestination.mockRejectedValueOnce(error);
  const { result } = renderHook(() => useDestinationUpload({ onDenied: vi.fn() }));
  await act(async () => {
    await result.current.submit(parts);
  });
  return result;
}

function sentKeys(): unknown[] {
  return mocks.toDestination.mock.calls.map((call) => call[1]);
}

it.each([
  [
    'a different file with the same name, size and lastModified',
    {
      file: new File(['x,y\n9,9'], 'data.csv', {
        type: 'text/csv',
        lastModified: file.lastModified,
      }),
    },
  ],
  ['a different file kind', { fileKind: 'assay' as const }],
  [
    'a different destination',
    { destination: { ...parts.destination, unit_id: 'dddddddd-1111-4222-8333-444444444444' } },
  ],
  ['a different ETag', { etag: '"experiment:ffffffff-1111-4222-8333-444444444444:4"' }],
])('sends nothing for %s while the first outcome is unresolved', async (_case, change) => {
  const result = await submitFailing(new NetworkError('connection lost'));
  const [key] = sentKeys();

  let sent: unknown;
  await act(async () => {
    sent = await result.current.submit({ ...parts, ...change });
  });

  expect(sent).toBeNull();
  expect(sentKeys()).toEqual([key]);
  expect(result.current.pending?.key).toBe(key);
  expect(result.current.pending?.file).toBe(file);
});

it.each([
  ['409 command_busy', new APIError(409, 'Conflict', { detail: { code: 'command_busy' } })],
  ['a network failure', new NetworkError('connection lost')],
  ['a 5xx', new APIError(503, 'Service Unavailable', null)],
  ['an undecodable response', new ValidationError('Response validation failed', null)],
])('keeps the key and the request after %s and replays both', async (_case, error) => {
  const result = await submitFailing(error);
  const [key] = sentKeys();
  expect(result.current.pending?.key).toBe(key);

  mocks.toDestination.mockResolvedValueOnce(accepted);
  await act(async () => {
    await result.current.retry();
  });

  expect(sentKeys()).toEqual([key, key]);
  expect((mocks.toDestination.mock.calls[1][0] as FormData).get('file')).toBe(file);
  expect(result.current.pending).toBeNull();
});

it('clears the key after a decided refusal so the next submit is a fresh request', async () => {
  const result = await submitFailing(
    new APIError(409, 'Conflict', { detail: { code: 'unit_bound' } })
  );
  expect(result.current.pending).toBeNull();
  expect(result.current.failure).toEqual({
    kind: 'rejected',
    message: 'This planned unit already has an execution. Choose an empty unit.',
  });

  mocks.toDestination.mockResolvedValueOnce(accepted);
  await act(async () => {
    await result.current.submit(parts);
  });

  const [first, second] = sentKeys();
  expect(second).toEqual(expect.stringMatching(/^ui-/));
  expect(second).not.toBe(first);
});
