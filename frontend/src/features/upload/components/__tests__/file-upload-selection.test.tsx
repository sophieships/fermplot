import { act, fireEvent, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, type MockInstance, vi } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import type { FileUploadResponse } from '@/lib/api/endpoints/upload';
import {
  FILE_KIND,
  JOB,
  settle,
  stubUploadApi,
  TIMEZONE,
  UPLOAD,
  uploads,
} from '../../__tests__/upload-api';
import { plainUploadAccepted } from '../../__tests__/upload-fixtures';
import {
  press,
  readAs,
  renderUpload,
  selectFiles,
  textFile,
  uploadButton,
} from './file-upload-harness';

function dropZone(): HTMLElement {
  const input = document.getElementById('file-browse-input');
  if (!input?.parentElement) throw new Error('drop zone not rendered');
  return input.parentElement;
}

let api: ApiFetchStub;
let consoleError: MockInstance<typeof console.error>;

beforeEach(() => {
  consoleError = vi
    .spyOn(console, 'error')
    .mockReset()
    .mockImplementation(() => undefined);
  api = stubUploadApi();
});

describe('FileUpload default timezone', () => {
  it.each([
    { timezone: 'Asia/Kolkata', shown: 'Asia/Kolkata' },
    { timezone: 'Asia/Tokyo', shown: 'Japan Standard Time' },
  ])('shows the default timezone $timezone that it uploads with', async ({ timezone, shown }) => {
    api.on('get', TIMEZONE, { timezone });
    await renderUpload();
    await selectFiles('data.csv');

    expect(screen.getByRole('combobox', { name: 'Data timezone' })).toHaveDisplayValue(shown);
    expect(screen.getAllByRole('option', { name: shown })).toHaveLength(1);
    await press('Upload');
    expect(uploads(api)[0].get('timezone')).toBe(timezone);
  });

  it('asks for a timezone when the workspace default comes back empty', async () => {
    api.on('get', TIMEZONE, { timezone: '  ' });
    await renderUpload();
    await selectFiles('data.csv');

    expect(screen.getByText('Default timezone response was empty')).toBeInTheDocument();
    expect(uploadButton()).toBeDisabled();
  });

  it('asks for a timezone and keeps the upload disabled when the default cannot be read', async () => {
    api.on('get', TIMEZONE, refusal(500, 'settings unavailable'));
    await renderUpload();
    await selectFiles('data.csv');

    expect(screen.getByText('settings unavailable')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Data timezone' })).toHaveValue('');
    expect(uploadButton()).toBeDisabled();
  });

  it('reads the default timezone again on Retry', async () => {
    api.on(
      'get',
      TIMEZONE,
      inTurn(refusal(500, 'settings unavailable'), { timezone: 'Europe/Berlin' })
    );
    await renderUpload();
    await selectFiles('data.csv');

    await press('Retry');

    expect(screen.queryByText('settings unavailable')).not.toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Data timezone' })).toHaveValue('Europe/Berlin');
  });

  it('keeps a timezone chosen while the default was unavailable when Retry succeeds', async () => {
    api.on(
      'get',
      TIMEZONE,
      inTurn(refusal(500, 'settings unavailable'), { timezone: 'Europe/Berlin' })
    );
    await renderUpload();
    await selectFiles('data.csv');

    fireEvent.change(screen.getByRole('combobox', { name: 'Data timezone' }), {
      target: { value: 'Asia/Tokyo' },
    });
    await press('Retry');

    expect(screen.getByRole('combobox', { name: 'Data timezone' })).toHaveValue('Asia/Tokyo');
  });

  it('keeps the upload disabled while the default timezone loads', async () => {
    api.on('get', TIMEZONE, deferredReply<never>().promise);
    await renderUpload();
    await selectFiles('data.csv');

    expect(readAs()).toHaveDisplayValue('Time-series measurements');
    expect(uploadButton()).toBeDisabled();
  });
});

describe('FileUpload file kind', () => {
  it('leaves the read method unselected when the header check returns an unknown kind', async () => {
    // @ts-expect-error -- a newer server may name a kind this build does not know
    api.on('post', FILE_KIND, { file_kind: 'new_kind' });
    await renderUpload();
    await selectFiles('data.csv');

    expect(readAs()).toHaveDisplayValue('Choose how to read this file');
    expect(uploadButton()).toBeDisabled();
  });

  it('logs a header check that fails', async () => {
    api.on('post', FILE_KIND, refusal(500, 'header unreadable'));
    await renderUpload();
    await selectFiles('data.csv');

    expect(consoleError).toHaveBeenCalledWith(
      expect.stringContaining('header unreadable'),
      expect.objectContaining({ context: { operation: 'inferFileKind' } })
    );
  });

  it('does not log a header check cancelled by removing the file', async () => {
    api.on('post', FILE_KIND, deferredReply<never>().promise);
    await renderUpload();
    await selectFiles('data.csv');

    await press('Remove data.csv');

    expect(consoleError).not.toHaveBeenCalled();
  });

  it('keeps reading the new header when an earlier check is cancelled', async () => {
    api.on('post', FILE_KIND, deferredReply<never>().promise);
    await renderUpload();
    await selectFiles('first.csv');

    await press('Remove first.csv');
    await selectFiles('second.csv');

    expect(readAs()).toHaveDisplayValue('Reading the header…');
  });

  it('does not open the layout review for a file read as time series', async () => {
    await renderUpload();
    await selectFiles('data.csv');

    expect(uploadButton()).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Review layout' })).toBeNull();
  });
});

describe('FileUpload selection', () => {
  it('lists nothing before a file is chosen', async () => {
    await renderUpload();

    expect(screen.queryByRole('heading', { name: 'Selected Files:' })).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByText('Uploading...')).toBeNull();
  });

  it('groups system files without staging them', async () => {
    await renderUpload();
    await selectFiles('one.csv', '.DS_Store', 'Thumbs.db', '~$book.xlsx', '__MACOSX/copy.csv');
    expect(screen.getByText('Skipped system files (4)')).toBeVisible();
    expect(api.requestsTo('post', '/api/source-files')).toHaveLength(1);
  });

  it('removes only the file asked for', async () => {
    await renderUpload();
    await selectFiles('one.csv', 'two.csv');

    await press('Remove one.csv');

    expect(screen.queryByText('one.csv')).toBeNull();
    expect(screen.getByText('two.csv')).toBeInTheDocument();
  });

  it('marks the drop zone while a file is dragged over it and adds the dropped file', async () => {
    await renderUpload();
    expect(screen.getByText('Drop files, a folder or a ZIP here')).toBeInTheDocument();

    fireEvent.dragOver(dropZone());
    expect(screen.getByText('Release to drop files')).toBeInTheDocument();
    fireEvent.dragLeave(dropZone());
    expect(screen.getByText('Drop files, a folder or a ZIP here')).toBeInTheDocument();

    fireEvent.dragOver(dropZone());
    fireEvent.drop(dropZone(), { dataTransfer: { files: [textFile('dropped.csv')] } });
    await settle();

    expect(screen.getByText('Drop files, a folder or a ZIP here')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Selected Files:' })).toBeInTheDocument();
    expect(screen.getByText('dropped.csv')).toBeInTheDocument();
  });
});

describe('FileUpload without upload permission', () => {
  const reason = 'Viewers cannot upload files.';

  it('shows the reason and a disabled browse button', async () => {
    await renderUpload({ readOnlyReason: reason });

    expect(screen.getByText(reason)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Browse for files' })).toBeDisabled();
    expect(screen.queryByText('Drop files, a folder or a ZIP here')).toBeNull();
  });

  it('offers the browse button and drop zone when uploads are allowed', async () => {
    await renderUpload();

    const opened = vi.fn();
    screen.getByLabelText('Browse for files').addEventListener('click', opened);
    fireEvent.click(screen.getByRole('button', { name: 'Browse for files' }));
    expect(opened).toHaveBeenCalledOnce();
    expect(screen.getByText('Drop files, a folder or a ZIP here')).toBeInTheDocument();
  });

  it('ignores a dropped file', async () => {
    await renderUpload({ readOnlyReason: reason });

    fireEvent.drop(dropZone(), { dataTransfer: { files: [textFile('dropped.csv')] } });
    await settle();

    expect(screen.queryByRole('heading', { name: 'Selected Files:' })).toBeNull();
  });

  it('does not keep a drag that started while uploads were refused', async () => {
    const view = await renderUpload({ readOnlyReason: reason });
    fireEvent.dragOver(dropZone());

    view.update({});

    expect(screen.getByText('Drop files, a folder or a ZIP here')).toBeInTheDocument();
  });

  it('hides staging for files chosen before uploads were refused', async () => {
    const view = await renderUpload();
    await selectFiles('one.csv', 'two.csv');
    expect(screen.getByRole('heading', { name: 'Files to import' })).toBeInTheDocument();

    view.update({ readOnlyReason: reason });

    expect(screen.queryByRole('heading', { name: 'Files to import' })).toBeNull();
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
    api.on('post', UPLOAD, deferredReply<never>().promise);
    await renderUpload();
    await selectFiles('data.csv');

    await press('Upload');

    expect(screen.getByText('Uploading...')).toBeInTheDocument();
    expect(screen.getByText('0%')).toBeInTheDocument();
  });

  it('reports an upload the server finished at once, only in its own scope', async () => {
    api.on('post', UPLOAD, completed);
    const onUploadComplete = vi.fn();
    const onUploadQueued = vi.fn();
    const view = await renderUpload({ onUploadComplete, onUploadQueued });
    await selectFiles('data.csv');

    await press('Upload');

    expect(screen.getByText('Ingestion complete')).toBeInTheDocument();
    expect(screen.queryByText('Upload queued')).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Selected Files:' })).toBeNull();
    expect(onUploadComplete).toHaveBeenCalledWith(true, 'data.csv');
    expect(onUploadQueued).not.toHaveBeenCalled();

    view.update({
      scopeKey: 'user:other-workspace',
      onUploadComplete,
      onUploadQueued,
    });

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
    api.on('post', UPLOAD, receipt);
    const onUploadComplete = vi.fn();
    const onUploadQueued = vi.fn();
    await renderUpload({ onUploadComplete, onUploadQueued });
    await selectFiles('data.csv');
    expect(uploadButton()).toBeEnabled();
    await press('Upload');
    await act(async () => vi.advanceTimersByTimeAsync(1000));

    expect(screen.getByText('Upload status unavailable')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Upload' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retry status' })).toBeNull();
    expect(uploads(api)).toHaveLength(1);
    expect(api.requestsTo('get', JOB)).toEqual([]);
    expect(onUploadComplete).not.toHaveBeenCalled();
    expect(onUploadQueued).not.toHaveBeenCalled();
  });

  it('shows a failed upload as an error', async () => {
    api.on('post', UPLOAD, () => Promise.reject(new TypeError('Failed to fetch')));
    await renderUpload();
    await selectFiles('data.csv');

    await press('Upload');

    expect(screen.getByRole('alert')).toHaveTextContent(/^Failed to upload data\.csv/);
  });
});
