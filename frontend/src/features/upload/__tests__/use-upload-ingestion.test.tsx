import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { testQueryWrapper } from '@/__tests__/query-client';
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
});

it.each(['completed', 'superseded'])(
  'leaves the processing view when a plain upload job ends %s without a result',
  async (status) => {
    get.mockResolvedValue({
      id: run.job_id,
      data_source_id: run.data_source_id,
      run_id: run.run_id,
      status,
      current_step: 'deduplicated',
      result: null,
    });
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

    await waitFor(() => expect(onUploadComplete).toHaveBeenCalled(), { timeout: 3000 });
    expect(result.current.isProcessing).toBe(false);
    expect(result.current.isTerminalFailure).toBe(false);
    expect(result.current.isUnreportedOutcome).toBe(true);
  }
);
