import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { testQueryWrapper } from '@/__tests__/query-client';
import { ingestionJob } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import { useUploadIngestion } from '../hooks/use-upload-ingestion';
import { plainUploadAccepted as run } from './upload-fixtures';

const get = vi.hoisted(() => vi.fn());
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: { get },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);

beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

it.each(['completed', 'superseded'] as const)(
  'leaves the processing view when a plain upload job ends %s without a result',
  async (status) => {
    get.mockResolvedValue(
      ingestionJob({
        id: run.job_id,
        data_source_id: run.data_source_id,
        run_id: run.run_id,
        status,
        current_step: 'deduplicated',
        result: null,
      })
    );
    const onUploadComplete = vi.fn();
    const { result } = renderHook(
      () =>
        useUploadIngestion({
          scopeKey: 'principal:workspace',
          onUploadComplete,
          setUploadMessage: vi.fn(),
        }),
      { wrapper: testQueryWrapper() }
    );

    act(() => {
      result.current.setAcceptedUpload({
        job_id: run.job_id,
        filename: run.filename,
        status: 'pending',
        run,
        destination: null,
        place: null,
      });
    });
    expect(result.current.isProcessing).toBe(true);

    await act(async () => vi.advanceTimersByTimeAsync(1000));
    expect(onUploadComplete).toHaveBeenCalled();
    expect(result.current.isProcessing).toBe(false);
    expect(result.current.isTerminalFailure).toBe(false);
    expect(result.current.isUnreportedOutcome).toBe(true);
  }
);

it('stops scheduled reads and keeps the outcome unresolved for an unfamiliar job state', async () => {
  const detail = ingestionJob({ id: run.job_id });
  Reflect.set(detail, 'status', 'archived_by_worker');
  get.mockResolvedValue(detail);
  const onUploadComplete = vi.fn();
  const { result } = renderHook(
    () =>
      useUploadIngestion({
        scopeKey: 'principal:workspace',
        initialUpload: {
          job_id: run.job_id,
          filename: run.filename,
          status: 'pending',
          run,
          destination: null,
          place: null,
        },
        onUploadComplete,
        setUploadMessage: vi.fn(),
      }),
    { wrapper: testQueryWrapper() }
  );

  await act(async () => vi.advanceTimersByTimeAsync(60000));

  expect(result.current.jobDetail?.status).toBe('archived_by_worker');
  expect(get).toHaveBeenCalledTimes(1);
  expect(onUploadComplete).not.toHaveBeenCalled();
});
