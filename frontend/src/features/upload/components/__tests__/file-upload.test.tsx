import { createTestQueryClient } from '@/__tests__/query-client';
import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { APIError } from '@/lib/api/errors';
import { profileMatch } from '@/lib/validation/__tests__/source-profile-fixtures';
import { plainUploadAccepted } from '../../__tests__/upload-fixtures';
import FileUpload from '../file-upload';

const ingestionMocks = vi.hoisted(() => ({
  get: vi.fn(),
  retry: vi.fn(),
}));
const inferFileKind = vi.hoisted(() => vi.fn());
const plainUpload = vi.hoisted(() => vi.fn());
const sourceFiles = vi.hoisted(() => ({ stage: vi.fn(), inspect: vi.fn(), preview: vi.fn() }));
const revision = vi.hoisted(() => vi.fn());

vi.mock('@/lib/api', () => ({
  apiClient: {
    get: vi.fn(),
    post: vi.fn(),
    upload: vi.fn(),
  },
}) satisfies ApiModuleMock<typeof import('@/lib/api')>);

vi.mock('@/lib/api/endpoints/ingestions', () => ({
  ingestionsAPI: ingestionMocks,
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>);

vi.mock('@/lib/api/endpoints/upload', () => ({
  uploadAPI: { inferFileKind, plain: plainUpload },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/upload')>);

vi.mock('@/lib/api/endpoints/source-files', () => ({
  sourceFilesAPI: sourceFiles,
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/source-files')>);

vi.mock('@/lib/api/endpoints/source-profiles', () => ({
  sourceProfilesAPI: { revision },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/source-profiles')>);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

function renderUpload(ui: ReactElement) {
  const client = createTestQueryClient();
  return render(ui, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

import { apiClient } from '@/lib/api';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const accepted = plainUploadAccepted;

const result = {
  file_id: accepted.file_id,
  run_id: accepted.run_id,
  data_revision: '1',
  filename: accepted.filename,
  rows_processed: 3,
  columns_detected: ['Time (h)', 'OD 600'],
  time_ranges: { 'OD 600': [0, 24] },
  resolution_status: {
    resolved: ['OD 600'],
    auto_created: [],
    ambiguous: {},
    fallback: [],
    unresolved: [],
  },
  skipped_measurements: [],
  warnings: [],
};

function job(status: string, overrides: Record<string, unknown> = {}) {
  return {
    id: accepted.job_id,
    data_source_id: accepted.data_source_id,
    run_id: accepted.run_id,
    filename: accepted.filename,
    status,
    actor: 'tester',
    current_step: status === 'pending' ? 'queued' : 'curate',
    step_details: {},
    failure_kind: null,
    error_code: null,
    safe_error_message: null,
    retry_allowed: false,
    result: status === 'completed' ? result : null,
    job_attempt: status === 'pending' ? 0 : 1,
    last_error_at: null,
    started_at: null,
    completed_at: status === 'completed' ? '2026-08-29T12:00:05Z' : null,
    created_at: '2026-08-29T12:00:00Z',
    updated_at: '2026-08-29T12:00:00Z',
    ...overrides,
  };
}

function selectFile(name = 'data.csv'): void {
  const input = document.getElementById('file-browse-input') as HTMLInputElement;
  fireEvent.change(input, {
    target: { files: [new File(['a,b\n1,2'], name, { type: 'text/csv' })] },
  });
}

async function submitUpload(scopeKey = 'user:workspace') {
  const view = renderUpload(<FileUpload scopeKey={scopeKey} />);
  selectFile();
  await act(async () => {});
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  });
  expect(screen.getByText('Upload queued')).toBeInTheDocument();
  return view;
}

describe('FileUpload durable ingestion progress', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    vi.mocked(apiClient.get).mockResolvedValue({ timezone: 'UTC' });
    plainUpload.mockResolvedValue(accepted);
    inferFileKind.mockResolvedValue({ file_kind: 'timeseries' });
    ingestionMocks.get.mockResolvedValue(job('pending'));
    ingestionMocks.retry.mockResolvedValue({
      id: accepted.job_id,
      data_source_id: accepted.data_source_id,
      run_id: accepted.run_id,
      status: 'pending',
      current_step: 'operator_retry',
      created_at: '2026-08-29T12:00:00Z',
      completed_at: null,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('explains server storage exhaustion on a plain upload', async () => {
    plainUpload.mockRejectedValue(new APIError(409, 'Conflict', {
      detail: { code: 'retained_capacity_exhausted' },
    }));
    renderUpload(<FileUpload scopeKey="user:workspace" />);
    selectFile();
    await act(async () => {});
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Upload' })); });
    expect(screen.getByText('Failed to upload data.csv: The server is out of storage for uploads.'))
      .toBeInTheDocument();
  });

  it('queues the selected file kind without claiming completion', async () => {
    await submitUpload();

    expect(screen.getByText(/safely stored/i)).toBeInTheDocument();
    expect(screen.queryByText('Ingestion complete')).not.toBeInTheDocument();
    expect(screen.queryByText('Upload Analysis Complete')).not.toBeInTheDocument();
    const formData = plainUpload.mock.calls[0][0] as FormData;
    expect(formData.get('file_kind')).toBe('timeseries');
  });

  it('preselects the kind the header identifies and uploads with it', async () => {
    inferFileKind.mockResolvedValue({ file_kind: 'assay' });
    renderUpload(<FileUpload scopeKey="user:workspace" />);
    selectFile();
    await act(async () => {});

    expect(screen.getByRole('combobox', { name: 'Read file as' })).toHaveDisplayValue(
      'Sample and assay results'
    );
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Upload' })); });
    const formData = plainUpload.mock.calls[0][0] as FormData;
    expect(formData.get('file_kind')).toBe('assay');
  });

  it('routes a header neither parser identifies to the layout review', async () => {
    inferFileKind.mockResolvedValue({ file_kind: null });
    renderUpload(<FileUpload scopeKey="user:workspace" />);
    selectFile();
    await act(async () => {});

    const kind = screen.getByRole('combobox', { name: 'Read file as' });
    expect(kind).toHaveDisplayValue('Another layout, reviewed');
    expect(screen.getByRole('button', { name: 'Review layout' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Upload' })).not.toBeInTheDocument();

    fireEvent.change(kind, { target: { value: 'assay' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Upload' })); });
    const formData = plainUpload.mock.calls[0][0] as FormData;
    expect(formData.get('file_kind')).toBe('assay');
  });

  it('reads a workbook only under a reviewed layout', async () => {
    renderUpload(<FileUpload scopeKey="user:workspace" />);
    selectFile('export.xlsx');
    await act(async () => {});

    expect(screen.getByRole('combobox', { name: 'Read file as' })).toHaveDisplayValue(
      'Another layout, reviewed'
    );
    expect(screen.getByRole('option', { name: 'Time-series measurements' })).toBeDisabled();
    expect(inferFileKind).not.toHaveBeenCalled();
  });

  it.each(['.xls', '.xlsm'])('shows why a %s workbook cannot be reviewed', async (extension) => {
    const message = `A ${extension} workbook cannot be read; save it as .xlsx`;
    sourceFiles.stage.mockRejectedValue(
      new APIError(422, 'Unprocessable Content', {
        detail: { extension, code: 'layout_workbook_format_unsupported', message },
      })
    );
    renderUpload(<FileUpload scopeKey="user:workspace" />);
    selectFile(`export${extension}`);
    await act(async () => {});
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Review layout' }));
    });

    expect(screen.getByText(message)).toBeVisible();
    expect(sourceFiles.inspect).not.toHaveBeenCalled();
  });

  it('queues a staged file under the profile it matches exactly and names it', async () => {
    const stagedId = 'ffffffff-ffff-4fff-8fff-ffffffffffff';
    const match = profileMatch('exact');
    sourceFiles.stage.mockResolvedValue({ result: { kind: 'staged_source_file', id: stagedId } });
    sourceFiles.inspect.mockResolvedValue({
      schema_version: 1,
      container: { kind: 'delimited', encoding: 'utf-8', delimiter: 'tab' },
      header_row: 1,
      sheets: [],
      groups: [],
      sample: [{ row: 1, cells: ['Time (min)'] }],
      proposal: { fields: {}, questions: [] },
      channels: [],
      refusal: null,
      matches: [match],
    });
    revision.mockResolvedValue({ layout: { target: 'samples' } });
    plainUpload.mockResolvedValue({ ...accepted, source_profile: match.profile });
    renderUpload(<FileUpload scopeKey="user:workspace" />);
    selectFile('export.txt');
    await act(async () => {});
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Review layout' }));
    });
    await act(async () => vi.advanceTimersByTimeAsync(10));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
    });

    const formData = plainUpload.mock.calls[0][0] as FormData;
    expect(formData.get('staged_file_id')).toBe(stagedId);
    expect(formData.get('source_profile_revision_id')).toBe(match.profile.revision.id);
    expect(formData.get('file_kind')).toBe('assay');
    expect(sourceFiles.preview).not.toHaveBeenCalled();
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
    expect(screen.getByText('Profile Bioreactor export, revision 1')).toBeInTheDocument();
    const { id, revision: read } = match.profile;
    expect(screen.getByRole('link', { name: 'Batch ingest' })).toHaveAttribute(
      'href',
      `/data-library/source-profiles/${id}/batch?revision=${read.id}`
    );
  });

  it('keeps a kind chosen while the header is still being read', async () => {
    let answer: (value: { file_kind: 'timeseries' }) => void = () => {};
    inferFileKind.mockReturnValue(new Promise((resolve) => { answer = resolve; }));
    renderUpload(<FileUpload scopeKey="user:workspace" />);
    selectFile();
    await act(async () => {});

    const kind = screen.getByRole('combobox', { name: 'Read file as' });
    expect(kind).toHaveDisplayValue('Reading the header…');
    fireEvent.change(kind, { target: { value: 'assay' } });
    await act(async () => answer({ file_kind: 'timeseries' }));

    expect(kind).toHaveDisplayValue('Sample and assay results');
  });

  it('leaves the kind unchosen when the header cannot be checked', async () => {
    inferFileKind.mockRejectedValue(new APIError(500, 'Internal Server Error', {}));
    renderUpload(<FileUpload scopeKey="user:workspace" />);
    selectFile();
    await act(async () => {});

    expect(screen.getByRole('combobox', { name: 'Read file as' })).toHaveDisplayValue(
      'Choose how to read this file'
    );
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
  });

  it('polls to completion and waits for the user to open the run', async () => {
    ingestionMocks.get.mockResolvedValue(job('completed'));
    await submitUpload();

    await act(async () => vi.advanceTimersByTimeAsync(1000));

    expect(screen.getByText('Ingestion complete')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View run' })).toHaveAttribute(
      'href',
      `/runs/${accepted.run_id}`
    );
  });

  it('tracks each plain upload to its own result', async () => {
    const second = { ...accepted, job_id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee', filename: 'more.csv' };
    plainUpload.mockResolvedValueOnce(accepted).mockResolvedValueOnce(second);
    ingestionMocks.get.mockImplementation(async (jobId: string) =>
      jobId === accepted.job_id
        ? job('completed')
        : job('completed', { id: second.job_id, result: { ...result, rows_processed: 7 } })
    );
    await submitUpload();
    selectFile('more.csv');
    await act(async () => {});
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Upload' })); });
    expect(screen.getAllByText('Upload queued')).toHaveLength(2);

    await act(async () => vi.advanceTimersByTimeAsync(1000));

    expect(screen.getAllByText('Ingestion complete')).toHaveLength(2);
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByText('7')).toBeInTheDocument();
  });

  it('refreshes immediately on reconnect instead of waiting for the timer', async () => {
    await submitUpload();
    expect(ingestionMocks.get).not.toHaveBeenCalled();

    await act(async () => {
      window.dispatchEvent(new Event('online'));
    });

    expect(ingestionMocks.get).toHaveBeenCalledTimes(1);
    expect(ingestionMocks.get.mock.calls[0][0]).toBe(accepted.job_id);
  });

  it('backs polling off and caps the interval at five seconds', async () => {
    await submitUpload();

    await act(async () => vi.advanceTimersByTimeAsync(1000));
    await act(async () => vi.advanceTimersByTimeAsync(2000));
    await act(async () => vi.advanceTimersByTimeAsync(4000));
    await act(async () => vi.advanceTimersByTimeAsync(5000));

    expect(ingestionMocks.get).toHaveBeenCalledTimes(4);
  });

  it('aborts an outstanding poll when the component unmounts', async () => {
    let pollSignal: AbortSignal | undefined;
    ingestionMocks.get.mockImplementation((_jobId: string, config: { signal?: AbortSignal }) => {
      pollSignal = config?.signal;
      return new Promise(() => undefined);
    });
    const view = await submitUpload();
    await act(async () => vi.advanceTimersByTimeAsync(1000));

    view.unmount();

    expect(pollSignal?.aborted).toBe(true);
  });

  it('aborts and clears old-workspace progress when scope changes', async () => {
    let pollSignal: AbortSignal | undefined;
    ingestionMocks.get.mockImplementation((_jobId: string, config: { signal?: AbortSignal }) => {
      pollSignal = config?.signal;
      return new Promise(() => undefined);
    });
    const view = await submitUpload('user:workspace-a');
    await act(async () => vi.advanceTimersByTimeAsync(1000));

    view.rerender(<FileUpload scopeKey="user:workspace-b" />);

    expect(screen.queryByText('Upload queued')).not.toBeInTheDocument();
    expect(pollSignal?.aborted).toBe(true);
    expect(plainUpload).toHaveBeenCalledTimes(1);
  });

  it('renders a safe terminal failure and resumes polling after retry', async () => {
    ingestionMocks.get.mockResolvedValue(
      job('dead_letter', {
        failure_kind: 'exhausted',
        safe_error_message: 'Ingestion could not be completed. Retry later.',
        retry_allowed: true,
      })
    );
    await submitUpload();
    await act(async () => vi.advanceTimersByTimeAsync(1000));

    expect(screen.getByText('Ingestion could not be completed')).toBeInTheDocument();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Retry ingestion' }));
    });

    expect(ingestionMocks.retry).toHaveBeenCalledTimes(1);
    expect(ingestionMocks.retry).toHaveBeenCalledWith(accepted.job_id, expect.stringMatching(/^ui-/));
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
  });

  it('retries an unconfirmed ingestion retry with the same key and names a refusal', async () => {
    ingestionMocks.get.mockResolvedValue(job('dead_letter', { retry_allowed: true }));
    ingestionMocks.retry
      .mockRejectedValueOnce(new APIError(503, 'Unavailable'))
      .mockRejectedValueOnce(
        new APIError(409, 'Conflict', { detail: { code: 'ingestion_not_retryable' } })
      );
    await submitUpload();
    await act(async () => vi.advanceTimersByTimeAsync(1000));
    const retry = () =>
      act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Retry ingestion' }));
      });

    await retry();
    expect(screen.getByText(/Retry could not be queued: The result could not be confirmed/))
      .toBeInTheDocument();
    await retry();

    const [[, firstKey], [, secondKey]] = ingestionMocks.retry.mock.calls;
    expect(secondKey).toBe(firstKey);
    expect(
      screen.getByText('Retry could not be queued: This ingestion job can no longer be retried.')
    ).toBeInTheDocument();
  });

  it('preserves progress through rate limiting and clears the warning on recovery', async () => {
    vi.spyOn(Math, 'random').mockReturnValue(0);
    ingestionMocks.get
      .mockResolvedValueOnce(job('running'))
      .mockRejectedValue(new APIError(429, 'Too many requests'));
    await submitUpload();
    await act(async () => vi.advanceTimersByTimeAsync(1000));
    await act(async () => vi.advanceTimersByTimeAsync(2000));
    expect(screen.getByText('Processing upload')).toBeInTheDocument();
    expect(screen.getByText(/Too many status requests/)).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTimeAsync(1599));
    expect(ingestionMocks.get).toHaveBeenCalledTimes(2);
    ingestionMocks.get.mockResolvedValue(job('completed'));
    await act(async () => vi.advanceTimersByTimeAsync(1));
    expect(screen.getByText('Ingestion complete')).toBeInTheDocument();
    expect(screen.queryByText('Status unavailable')).not.toBeInTheDocument();
    vi.mocked(Math.random).mockRestore();
  });

  it.each([
    401, 403, 404,
  ])('pauses %s until manual retry, including focus and visibility', async (status) => {
    ingestionMocks.get.mockRejectedValue(new APIError(status, 'Unavailable'));
    await submitUpload();
    await act(async () => vi.advanceTimersByTimeAsync(1000));
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      document.dispatchEvent(new Event('visibilitychange'));
      window.dispatchEvent(new Event('online'));
      await vi.advanceTimersByTimeAsync(60000);
    });
    expect(ingestionMocks.get).toHaveBeenCalledTimes(1);
    ingestionMocks.get.mockResolvedValue(job('completed'));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Retry status' }));
    });
    expect(screen.getByText('Ingestion complete')).toBeInTheDocument();
  });

  it('stops after ten failed reads until a retry, which is disabled while it reads', async () => {
    vi.spyOn(Math, 'random').mockReturnValue(0);
    ingestionMocks.get.mockRejectedValue(new APIError(503, 'Unavailable'));
    await submitUpload();
    await act(async () => vi.advanceTimersByTimeAsync(600000));
    expect(ingestionMocks.get).toHaveBeenCalledTimes(10);
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      window.dispatchEvent(new Event('online'));
      await vi.advanceTimersByTimeAsync(3600000);
    });
    expect(ingestionMocks.get).toHaveBeenCalledTimes(10);
    expect(screen.getByText(/^Status checks are unavailable\. Any displayed progress/))
      .toBeInTheDocument();

    let finishRead: (value: ReturnType<typeof job>) => void = () => undefined;
    ingestionMocks.get.mockImplementation(() => new Promise((resolve) => (finishRead = resolve)));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Retry status' }));
    });
    expect(ingestionMocks.get).toHaveBeenCalledTimes(11);
    expect(screen.getByRole('button', { name: 'Checking status…' })).toBeDisabled();
    await act(async () => finishRead(job('completed')));
    expect(screen.getByText('Ingestion complete')).toBeInTheDocument();
    vi.mocked(Math.random).mockRestore();
  });
});
