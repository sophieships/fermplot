import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import {
  ingestionJob,
  ingestionListItem,
  ingestionResult,
} from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import { ingestionsAPI } from '@/lib/api/endpoints/ingestions';
import { uploadAPI } from '@/lib/api/endpoints/upload';
import { UploadQueuedAlert } from '../components/upload-ingestion-outcome';
import UploadView from '../upload-view';

const state = vi.hoisted(() => ({ role: 'viewer', jobsError: null as Error | null }));
const retryJobs = vi.hoisted(() => vi.fn());

vi.mock(
  '@/lib/api/client',
  () =>
    ({
      apiClient: {
        get: vi.fn().mockResolvedValue({ timezone: 'UTC' }),
        post: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/client')>
);
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({
      uploadAPI: {
        limits: vi.fn(() => new Promise<never>(() => {})),
        inferFileKind: vi.fn().mockResolvedValue({ file_kind: null }),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/upload')>
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: {
        list: vi
          .fn()
          .mockResolvedValue({ jobs: [], total: 0, limit: 200, offset: 0, has_more: false }),
        listForRun: vi.fn(),
        get: vi.fn(),
        retry: vi.fn(),
        reprocess: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);
vi.mock('../hooks/use-ingestion-jobs', () => ({
  useIngestionJobs: () => ({
    data: state.jobsError ? undefined : { jobs: [] },
    isPending: false,
    isError: state.jobsError !== null,
    error: state.jobsError,
    refetch: vi.fn(),
    retry: retryJobs,
    isFetching: false,
  }),
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: () => false,
    retains: () => false,
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
const signedInAs = () => ({ role: state.role });

function renderView() {
  const client = createTestQueryClient();
  return renderAt(
    '/upload',
    <QueryClientProvider client={client}>
      <TestAuthProvider auth={signedInAs}>
        <UploadView />
      </TestAuthProvider>
    </QueryClientProvider>,
    { auth: signedInAs }
  );
}

describe('upload page by workspace role', () => {
  it('disables file selection for a viewer and says why', async () => {
    state.role = 'viewer';
    await renderView();

    expect(screen.getByRole('button', { name: 'Browse for files' })).toBeDisabled();
    expect(
      screen.getByText("You can see this workspace's uploads but not upload files.")
    ).toBeInTheDocument();

    const input = document.getElementById('file-browse-input') as HTMLInputElement;
    expect(input).toBeDisabled();
  });

  it('lets a technician choose a file', async () => {
    state.role = 'technician';
    await renderView();

    const input = document.getElementById('file-browse-input') as HTMLInputElement;
    expect(input).toBeEnabled();
    fireEvent.change(input, {
      target: { files: [new File(['t'], 'data.csv', { type: 'text/csv' })] },
    });
    expect(screen.getByText('data.csv')).toBeInTheDocument();
  });
});

afterEach(() => {
  vi.useRealTimers();
  state.jobsError = null;
});

it('lists the upload extensions and size limit from the server', async () => {
  vi.mocked(uploadAPI.limits).mockResolvedValueOnce({
    accepted_extensions: ['.csv'],
    specified_schema_extensions: ['.csv', '.xlsx'],
    accepted_media_types: ['text/csv'],
    layout_profile_extensions: ['.csv', '.tsv', '.txt', '.xlsx'],
    layout_profile_media_types: ['text/tab-separated-values'],
    layout_profile_max_bytes: 512 * 1024,
    station_extensions: ['.zip'],
    assay_readers: [
      { reader: 'cedex_bio_ht', extensions: ['.txt'] },
      { reader: 'vi_cell_xr', extensions: ['.txt'] },
      { reader: 'nucleoview', extensions: ['.csv', '.dat'] },
    ],
    max_file_size_bytes: 32 * 1024 * 1024,
  });
  await renderView();

  expect(await screen.findByText(/up to 32 MiB\./)).toHaveTextContent(
    '.csv, .tsv, .txt, .xlsx (reviewed layout), Specified schema (.csv, .xlsx), .zip (ambr 250 station), ' +
      'Cedex Bio HT export (.txt), Vi-CELL XR report (.txt), ' +
      'NucleoView NC-200 report (.csv, .dat), up to 32 MiB.'
  );
});

it('shows why recent uploads failed to load and retries them', async () => {
  state.jobsError = new Error('Ingestions unreachable');
  await renderView();

  expect(screen.getByText('Ingestions unreachable')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(retryJobs).toHaveBeenCalled();
});

it('finds an upload still in flight after a reload and follows it to its result', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const job = {
    id: 'job-1',
    data_source_id: 'source-1',
    run_id: 'run-1',
    created_at: '2026-10-22T00:00:00Z',
  };
  vi.mocked(ingestionsAPI.list).mockResolvedValueOnce({
    jobs: [
      ingestionListItem({ ...job, status: 'running', run_name: 'Run 1', filename: 'data.csv' }),
    ],
    total: 1,
    limit: 200,
    offset: 0,
    has_more: false,
  });
  vi.mocked(ingestionsAPI.get).mockResolvedValue(
    ingestionJob({
      ...job,
      status: 'completed',
      step_details: {},
      retry_allowed: false,
      job_attempt: 1,
      updated_at: '2026-10-22T00:01:00Z',
      result: ingestionResult({
        run_id: 'run-1',
        data_revision: '2',
        filename: 'data.csv',
        rows_processed: 42,
        columns_detected: ['od600'],
      }),
    })
  );
  await renderView();

  expect(await screen.findByText(/data\.csv is safely stored/)).toBeInTheDocument();
  expect(ingestionsAPI.list).toHaveBeenCalledWith(
    { origin: 'upload', started_by_me: true, status: ['pending', 'running'], limit: 200 },
    expect.any(Object)
  );
  await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(await screen.findByText('Ingestion complete')).toBeInTheDocument();
  expect(screen.getByText('42')).toBeInTheDocument();
  expect(ingestionsAPI.get).toHaveBeenCalledWith('job-1', expect.any(Object));
});

it('labels the current ingestion step in words', () => {
  render(
    <UploadQueuedAlert
      acceptedUpload={{
        job_id: 'job-1',
        filename: 'data.csv',
        status: 'pending',
        run: null,
        destination: null,
        place: null,
      }}
      jobDetail={ingestionJob({
        id: 'job-1',
        data_source_id: 'source-1',
        run_id: 'run-1',
        status: 'running',
        current_step: 'operator_retry',
        step_details: {},
        retry_allowed: false,
        job_attempt: 1,
        created_at: '2026-10-22T00:00:00Z',
        updated_at: '2026-10-22T00:00:00Z',
      })}
    />
  );
  expect(screen.getByText('Operator retry')).toBeInTheDocument();
});
