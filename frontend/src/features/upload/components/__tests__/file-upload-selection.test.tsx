import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, screen } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import type { FileUploadResponse } from '@/lib/api/endpoints/upload';
import { plainUploadAccepted } from '../../__tests__/upload-fixtures';
import FileUpload from '../file-upload';

const getTimezone = vi.hoisted(() => vi.fn());
const getIngestion = vi.hoisted(() => vi.fn());
const inferFileKind = vi.hoisted(() => vi.fn());
const plainUpload = vi.hoisted(() => vi.fn());

vi.mock(
  '@/lib/api/client',
  () =>
    ({ apiClient: { get: getTimezone, post: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/client')
    >
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({ ingestionsAPI: { get: getIngestion } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({ uploadAPI: { inferFileKind, plain: plainUpload } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/upload')
    >
);
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({
      sourceFilesAPI: { stage: vi.fn(), inspect: vi.fn(), preview: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/source-files')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

function csv(name: string): File {
  return new File(['a,b\n1,2'], name, { type: 'text/csv' });
}

function choose(...names: string[]): void {
  const input = document.getElementById('file-browse-input') as HTMLInputElement;
  fireEvent.change(input, { target: { files: names.map(csv) } });
}

function dropZone(): HTMLElement {
  const input = document.getElementById('file-browse-input');
  if (!input?.parentElement) throw new Error('drop zone not rendered');
  return input.parentElement;
}

// Awaiting renderAt yields after the draw, and the timezone read settles in that gap.
function renderUpload(ui: ReactElement) {
  const client = createTestQueryClient();
  return act(() =>
    renderAt('/', ui, {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    })
  );
}

function pendingUntilAborted(_file: File, config?: { signal?: AbortSignal }): Promise<never> {
  return new Promise((_resolve, reject) => {
    config?.signal?.addEventListener('abort', () => reject(config.signal?.reason));
  });
}

async function settle(): Promise<void> {
  await act(async () => {});
}

beforeEach(() => {
  vi.clearAllMocks();
  getTimezone.mockResolvedValue({ timezone: 'UTC' });
  inferFileKind.mockResolvedValue({ file_kind: 'timeseries' });
});

describe('FileUpload default timezone', () => {
  it('asks for a timezone when the workspace default comes back empty', async () => {
    getTimezone.mockResolvedValue({ timezone: '  ' });
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    expect(screen.getByText('Default timezone response was empty')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
  });

  it('asks for a timezone and keeps the upload disabled when the default cannot be read', async () => {
    getTimezone.mockRejectedValue(new Error('settings unavailable'));
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    expect(screen.getByText('settings unavailable')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Data timezone' })).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
  });

  it('reads the default timezone again on Retry', async () => {
    getTimezone.mockRejectedValueOnce(new Error('settings unavailable'));
    getTimezone.mockResolvedValueOnce({ timezone: 'Europe/Berlin' });
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await settle();

    expect(screen.queryByText('settings unavailable')).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Data timezone' })).toHaveValue('Europe/Berlin');
  });

  it('keeps a timezone chosen while the default was unavailable when Retry succeeds', async () => {
    getTimezone.mockRejectedValueOnce(new Error('settings unavailable'));
    getTimezone.mockResolvedValueOnce({ timezone: 'Europe/Berlin' });
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    fireEvent.change(screen.getByRole('combobox', { name: 'Data timezone' }), {
      target: { value: 'Asia/Tokyo' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await settle();

    expect(screen.getByRole('combobox', { name: 'Data timezone' })).toHaveValue('Asia/Tokyo');
  });

  it('keeps the upload disabled while the default timezone loads', async () => {
    getTimezone.mockReturnValue(new Promise(() => undefined));
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    expect(screen.getByRole('combobox', { name: 'Read file as' })).toHaveDisplayValue(
      'Time-series measurements'
    );
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
  });
});

describe('FileUpload file kind', () => {
  it('leaves the read method unselected when the header check returns an unknown kind', async () => {
    inferFileKind.mockResolvedValue({ file_kind: 'new_kind' });
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    expect(screen.getByRole('combobox', { name: 'Read file as' })).toHaveDisplayValue(
      'Choose how to read this file'
    );
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
  });

  it('logs a header check that fails', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    inferFileKind.mockRejectedValue(new Error('header unreadable'));
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    expect(consoleError).toHaveBeenCalledWith(
      expect.stringContaining('header unreadable'),
      expect.objectContaining({ context: { operation: 'inferFileKind' } })
    );
  });

  it('does not log a header check cancelled by removing the file', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    inferFileKind.mockImplementation(pendingUntilAborted);
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    fireEvent.click(screen.getByRole('button', { name: 'Remove data.csv' }));
    await settle();

    expect(consoleError).not.toHaveBeenCalled();
  });

  it('keeps reading the new header when an earlier check is cancelled', async () => {
    inferFileKind.mockImplementation(pendingUntilAborted);
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('first.csv');
    await settle();

    fireEvent.click(screen.getByRole('button', { name: 'Remove first.csv' }));
    choose('second.csv');
    await settle();

    expect(screen.getByRole('combobox', { name: 'Read file as' })).toHaveDisplayValue(
      'Reading the header…'
    );
  });

  it('does not open the layout review for a file read as time series', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    expect(screen.getByRole('button', { name: 'Upload' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Review layout' })).toBeNull();
  });
});

describe('FileUpload selection', () => {
  it('lists nothing before a file is chosen', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" />);

    expect(screen.queryByRole('heading', { name: 'Selected Files:' })).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByText('Uploading...')).toBeNull();
  });

  it('removes only the file asked for', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('one.csv', 'two.csv');
    await settle();

    fireEvent.click(screen.getByRole('button', { name: 'Remove one.csv' }));

    expect(screen.queryByText('one.csv')).toBeNull();
    expect(screen.getByText('two.csv')).toBeInTheDocument();
  });

  it('marks the drop zone while a file is dragged over it and adds the dropped file', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    expect(screen.getByText('Drag and drop a file here')).toBeInTheDocument();

    fireEvent.dragOver(dropZone());
    expect(screen.getByText('Release to drop files')).toBeInTheDocument();
    fireEvent.dragLeave(dropZone());
    expect(screen.getByText('Drag and drop a file here')).toBeInTheDocument();

    fireEvent.dragOver(dropZone());
    fireEvent.drop(dropZone(), { dataTransfer: { files: [csv('dropped.csv')] } });
    await settle();

    expect(screen.getByText('Drag and drop a file here')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Selected Files:' })).toBeInTheDocument();
    expect(screen.getByText('dropped.csv')).toBeInTheDocument();
  });
});

describe('FileUpload without upload permission', () => {
  const reason = 'Viewers cannot upload files.';

  it('shows the reason and a disabled browse button', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" readOnlyReason={reason} />);

    expect(screen.getByText(reason)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Browse for files' })).toBeDisabled();
    expect(screen.queryByText('Drag and drop a file here')).toBeNull();
  });

  it('offers the browse label and drop zone when uploads are allowed', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" />);

    expect(screen.queryByRole('button', { name: 'Browse for files' })).toBeNull();
    expect(screen.getByText('Browse for files')).toBeInTheDocument();
    expect(screen.getByText('Drag and drop a file here')).toBeInTheDocument();
  });

  it('ignores a dropped file', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" readOnlyReason={reason} />);

    fireEvent.drop(dropZone(), { dataTransfer: { files: [csv('dropped.csv')] } });
    await settle();

    expect(screen.queryByRole('heading', { name: 'Selected Files:' })).toBeNull();
  });

  it('does not keep a drag that started while uploads were refused', async () => {
    const view = await renderUpload(
      <FileUpload scopeKey="user:workspace" readOnlyReason={reason} />
    );
    fireEvent.dragOver(dropZone());

    view.rerender(<FileUpload scopeKey="user:workspace" />);

    expect(screen.getByText('Drag and drop a file here')).toBeInTheDocument();
  });

  it('hides staging for files chosen before uploads were refused', async () => {
    const view = await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('one.csv', 'two.csv');
    await settle();
    expect(screen.getByRole('button', { name: 'Stage 2 files' })).toBeInTheDocument();

    view.rerender(<FileUpload scopeKey="user:workspace" readOnlyReason={reason} />);

    expect(screen.queryByRole('button', { name: 'Stage 2 files' })).toBeNull();
  });
});

describe('FileUpload plain upload', () => {
  afterEach(() => vi.useRealTimers());

  const completed: FileUploadResponse = {
    file_id: null,
    job_id: null,
    data_source_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
    run_id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
    data_revision: '1',
    filename: 'data.csv',
    status: 'completed',
    rows_processed: 3,
    columns_detected: ['Time (h)', 'OD 600'],
    time_ranges: {},
    resolution_status: null,
    is_duplicate: false,
    skipped_measurements: [],
    source_profile: null,
    warnings: [],
    interpretation: {
      kind: 'timeseries',
      timezone: 'UTC',
      timestamp_policy: 'strict_iso8601_v1',
      parser_version: 'fermplot_csv_v3',
      fingerprint: 'a'.repeat(64),
      options: null,
    },
  };

  it('shows progress while the file is sent', async () => {
    plainUpload.mockReturnValue(new Promise(() => undefined));
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
    });

    expect(screen.getByText('Uploading...')).toBeInTheDocument();
    expect(screen.getByText('0%')).toBeInTheDocument();
  });

  it('reports an upload the server finished at once, only in its own scope', async () => {
    plainUpload.mockResolvedValue(completed);
    const onUploadComplete = vi.fn();
    const onUploadQueued = vi.fn();
    const view = await renderUpload(
      <FileUpload
        scopeKey="user:workspace"
        onUploadComplete={onUploadComplete}
        onUploadQueued={onUploadQueued}
      />
    );
    choose('data.csv');
    await settle();

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
    });

    expect(screen.getByText('Ingestion complete')).toBeInTheDocument();
    expect(screen.queryByText('Upload queued')).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Selected Files:' })).toBeNull();
    expect(onUploadComplete).toHaveBeenCalledWith(true, 'data.csv');
    expect(onUploadQueued).not.toHaveBeenCalled();

    view.rerender(
      <FileUpload
        scopeKey="user:other-workspace"
        onUploadComplete={onUploadComplete}
        onUploadQueued={onUploadQueued}
      />
    );

    expect(screen.queryByText('Ingestion complete')).toBeNull();
  });

  it.each([
    ['__proto__', null],
    ['__proto__', plainUploadAccepted.job_id],
    ['future_file_status', null],
    ['future_file_status', plainUploadAccepted.job_id],
    ['pending', null],
  ] as const)('shows an unavailable status for %s with job ID %s', async (status, jobId) => {
    vi.useFakeTimers();
    const receipt = { ...completed, job_id: jobId };
    Reflect.set(receipt, 'status', status);
    plainUpload.mockResolvedValue(receipt);
    const onUploadComplete = vi.fn();
    const onUploadQueued = vi.fn();
    await renderUpload(
      <FileUpload onUploadComplete={onUploadComplete} onUploadQueued={onUploadQueued} />
    );
    choose('data.csv');
    await settle();
    const upload = screen.getByRole('button', { name: 'Upload' });
    expect(upload).toBeEnabled();
    await act(async () => fireEvent.click(upload));
    await act(async () => vi.advanceTimersByTimeAsync(1000));

    expect(screen.getByText('Upload status unavailable')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Upload' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retry status' })).toBeNull();
    expect(plainUpload).toHaveBeenCalledTimes(1);
    expect(getIngestion).not.toHaveBeenCalled();
    expect(onUploadComplete).not.toHaveBeenCalled();
    expect(onUploadQueued).not.toHaveBeenCalled();
  });

  it('shows a failed upload as an error', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    plainUpload.mockRejectedValue(new Error('connection reset'));
    await renderUpload(<FileUpload scopeKey="user:workspace" />);
    choose('data.csv');
    await settle();

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
    });

    expect(screen.getByRole('alert')).toHaveTextContent(/^Failed to upload data\.csv/);
  });
});
