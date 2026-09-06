import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { NetworkError } from '@/lib/api/errors';
import { useDestinationUpload } from '../hooks/use-destination-upload';

const mocks = vi.hoisted(() => ({ toDestination: vi.fn() }));
vi.mock('@/lib/api/endpoints/upload', () => ({
  uploadAPI: { limits: vi.fn(), toDestination: mocks.toDestination },
}));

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
