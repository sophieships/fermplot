import { act, fireEvent, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import { ingestionJob, ingestionResult } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { IngestionJobDetail } from '@/lib/api/endpoints/ingestions';
import type { FileUploadAcceptedResponse } from '@/lib/api/endpoints/upload';
import {
  FILE_KIND,
  INSPECTION,
  JOB,
  RETRY_JOB,
  replayKey,
  STAGE,
  settle,
  stubUploadApi,
  UPLOAD,
  uploads,
} from '../../__tests__/upload-api';
import { plainUploadAccepted as accepted } from '../../__tests__/upload-fixtures';
import {
  press,
  readAs,
  renderUpload,
  SCOPE,
  selectFiles,
  uploadButton,
} from './file-upload-harness';

const result = ingestionResult({
  file_id: accepted.file_id,
  run_id: accepted.run_id,
  filename: accepted.filename,
  rows_processed: 3,
  columns_detected: ['Time (h)', 'OD 600'],
  time_ranges: { 'OD 600': [0, 24] },
  resolution_status: { resolved: ['OD 600'], ambiguous: {}, unresolved: [] },
});

function job(
  status: IngestionJobDetail['status'],
  overrides: Partial<IngestionJobDetail> = {}
): IngestionJobDetail {
  return ingestionJob({
    id: accepted.job_id,
    data_source_id: accepted.data_source_id,
    run_id: accepted.run_id,
    filename: accepted.filename,
    status,
    current_step: status === 'pending' ? 'queued' : 'curate',
    result: status === 'completed' ? result : null,
    ...overrides,
  });
}

let api: ApiFetchStub;
const polls = () => api.requestsTo('get', JOB);
const advance = (ms: number) => act(async () => vi.advanceTimersByTimeAsync(ms));

async function openWithFile(name = 'data.csv') {
  const view = await renderUpload();
  await selectFiles(name);
  await act(() => vi.dynamicImportSettled());
  return view;
}

async function submitUpload(scopeKey = SCOPE) {
  const view = await renderUpload({ scopeKey });
  await selectFiles('data.csv');
  await press('Upload');
  expect(screen.getByText('Upload queued')).toBeInTheDocument();
  return view;
}

describe('FileUpload durable ingestion progress', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    api = stubUploadApi();
    api.on('get', JOB, job('pending'));
    api.on('post', RETRY_JOB, {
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
    vi.restoreAllMocks();
  });

  it('explains server storage exhaustion on a plain upload', async () => {
    api.on('post', UPLOAD, refusal(409, { code: 'retained_capacity_exhausted' }));
    await openWithFile();
    await press('Upload');
    expect(
      screen.getByText(
        'Failed to upload data.csv: The server is out of storage for uploads. Ask an administrator to free space.'
      )
    ).toBeInTheDocument();
  });

  it('queues the selected file kind without claiming completion', async () => {
    await submitUpload();

    expect(screen.getByText(/safely stored/i)).toBeInTheDocument();
    expect(screen.queryByText('Ingestion complete')).not.toBeInTheDocument();
    expect(screen.queryByText('Upload Analysis Complete')).not.toBeInTheDocument();
    expect(uploads(api)[0].get('file_kind')).toBe('timeseries');
  });

  it('preselects the kind the header identifies and uploads with it', async () => {
    api.on('post', FILE_KIND, { file_kind: 'assay' });
    await openWithFile();

    expect(readAs()).toHaveDisplayValue('Sample and assay results');
    await press('Upload');
    expect(uploads(api)[0].get('file_kind')).toBe('assay');
  });

  it('routes a header neither parser identifies to the layout review', async () => {
    api.on('post', FILE_KIND, { file_kind: null });
    await openWithFile();

    const kind = readAs();
    expect(kind).toHaveDisplayValue('Another layout, reviewed');
    expect(
      await vi.waitFor(() => screen.getByRole('button', { name: 'Review layout' }))
    ).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'Upload' })).not.toBeInTheDocument();

    fireEvent.change(kind, { target: { value: 'assay' } });
    await press('Upload');
    expect(uploads(api)[0].get('file_kind')).toBe('assay');
  });

  it('defaults to a reviewed layout for a workbook', async () => {
    await openWithFile('export.xlsx');

    expect(readAs()).toHaveDisplayValue('Another layout, reviewed');
    expect(screen.getByRole('option', { name: 'Time-series measurements' })).toBeDisabled();
    expect(api.requestsTo('post', FILE_KIND)).toEqual([]);
  });

  it.each(['.xls', '.xlsm'])('shows why a %s workbook cannot be reviewed', async (extension) => {
    const message = `A ${extension} workbook cannot be read; save it as .xlsx`;
    api.on(
      'post',
      STAGE,
      refusal(422, { extension, code: 'layout_workbook_format_unsupported', message })
    );
    await openWithFile(`export${extension}`);
    fireEvent.click(await vi.waitFor(() => screen.getByRole('button', { name: 'Review layout' })));
    await settle();

    expect(
      screen.getByText(
        'The workbook format is unsupported. Save a copy as .xlsx and select it again.'
      )
    ).toBeVisible();
    expect(api.requestsTo('get', INSPECTION)).toEqual([]);
  });

  it('keeps a kind chosen while the header is still being read', async () => {
    const header = deferredReply<{ file_kind: 'timeseries' }>();
    api.on('post', FILE_KIND, header.promise);
    await openWithFile();

    const kind = readAs();
    expect(kind).toHaveDisplayValue('Reading the header…');
    fireEvent.change(kind, { target: { value: 'assay' } });
    header.resolve({ file_kind: 'timeseries' });
    await settle();

    expect(kind).toHaveDisplayValue('Sample and assay results');
  });

  it('leaves the kind unchosen when the header cannot be checked', async () => {
    api.on('post', FILE_KIND, refusal(500, 'Header unreadable'));
    await openWithFile();

    expect(readAs()).toHaveDisplayValue('Choose how to read this file');
    expect(uploadButton()).toBeDisabled();
  });

  it.each(['pending', 'completed'] as const)(
    'keeps a %s job receipt queued when it has an extra data revision',
    async (status) => {
      const receipt: FileUploadAcceptedResponse & { data_revision: string } = {
        ...accepted,
        status,
        data_revision: '4',
      };
      api.on('post', UPLOAD, receipt);
      const onUploadComplete = vi.fn();
      await renderUpload({ onUploadComplete });
      await selectFiles('data.csv');
      await press('Upload');

      expect(screen.getByText('Upload queued')).toBeVisible();
      expect(onUploadComplete).not.toHaveBeenCalled();
    }
  );

  it('polls to completion and waits for the user to open the run', async () => {
    api.on('get', JOB, job('completed'));
    await submitUpload();

    await advance(1000);

    expect(screen.getByText('Ingestion complete')).toBeInTheDocument();
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View run' })).toHaveAttribute(
      'href',
      `/runs/${accepted.run_id}`
    );
  });

  it('distinguishes input rows from readings and hides empty time ranges', async () => {
    api.on(
      'get',
      JOB,
      job('completed', {
        result: { ...result, rows_processed: 195, time_ranges: {} },
        step_details: { curate: { rows_curated: 194 } },
      })
    );
    await submitUpload();
    await advance(1000);
    expect(screen.getByText('Input rows')).toBeVisible();
    expect(screen.getByText('195')).toBeVisible();
    expect(screen.getByText('194 readings imported')).toBeVisible();
    expect(screen.queryByText(/time ranges/i)).not.toBeInTheDocument();
  });

  it('tracks each plain upload to its own result', async () => {
    const second = {
      ...accepted,
      job_id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
      filename: 'more.csv',
    };
    api.on('post', UPLOAD, inTurn(accepted, second));
    api.on('get', JOB, ({ pathParams }) =>
      pathParams.job_id === accepted.job_id
        ? job('completed')
        : job('completed', { id: second.job_id, result: { ...result, rows_processed: 7 } })
    );
    await submitUpload();
    await selectFiles('more.csv');
    await press('Upload');
    expect(screen.getAllByText('Upload queued')).toHaveLength(2);

    await advance(1000);

    expect(screen.getAllByText('Ingestion complete')).toHaveLength(2);
    expect(screen.getByText('3')).toBeInTheDocument();
    expect(screen.getByText('7')).toBeInTheDocument();
  });

  it('refreshes immediately on reconnect instead of waiting for the timer', async () => {
    await submitUpload();
    expect(polls()).toEqual([]);

    window.dispatchEvent(new Event('online'));
    await settle();

    expect(polls().map(({ pathParams }) => pathParams.job_id)).toEqual([accepted.job_id]);
  });

  it('backs polling off and caps the interval at five seconds', async () => {
    await submitUpload();

    await advance(1000);
    await advance(2000);
    await advance(4000);
    await advance(5000);

    expect(polls()).toHaveLength(4);
  });

  it('aborts an outstanding poll when the component unmounts', async () => {
    api.on('get', JOB, deferredReply<IngestionJobDetail>().promise);
    const view = await submitUpload();
    await advance(1000);

    view.unmount();

    expect(polls().map(({ signal }) => signal?.aborted)).toEqual([true]);
  });

  it('aborts and clears old-workspace progress when scope changes', async () => {
    api.on('get', JOB, deferredReply<IngestionJobDetail>().promise);
    const view = await submitUpload('user:workspace-a');
    await advance(1000);

    view.update({ scopeKey: 'user:workspace-b' });

    expect(screen.queryByText('Upload queued')).not.toBeInTheDocument();
    expect(polls().map(({ signal }) => signal?.aborted)).toEqual([true]);
    expect(uploads(api)).toHaveLength(1);
  });

  it('shows a local timestamp format for a plain CSV without forcing UTC', async () => {
    api.on('get', JOB, job('dead_letter', { error_code: 'timestamp_format_invalid' }));
    await submitUpload();
    await advance(1000);
    expect(
      screen.getByText(/time zone selected above, in the format 2026-06-01 14:00\./)
    ).toBeVisible();
  });

  it('renders a safe terminal failure and resumes polling after retry', async () => {
    api.on(
      'get',
      JOB,
      job('dead_letter', {
        failure_kind: 'exhausted',
        safe_error_message: 'Ingestion could not be completed. Retry later.',
        retry_allowed: true,
      })
    );
    await submitUpload();
    await advance(1000);

    expect(screen.getByText(/^Could not import /)).toBeInTheDocument();
    await press('Retry ingestion');

    const retries = api.requestsTo('post', RETRY_JOB);
    expect(retries).toHaveLength(1);
    expect(retries[0].pathParams).toEqual({ job_id: accepted.job_id });
    expect(replayKey(retries[0])).toMatch(/^ui-/);
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
  });

  it('retries an unconfirmed ingestion retry with the same key and names a refusal', async () => {
    api.on('get', JOB, job('dead_letter', { retry_allowed: true }));
    api.on(
      'post',
      RETRY_JOB,
      inTurn(refusal(503, 'Unavailable'), refusal(409, { code: 'ingestion_not_retryable' }))
    );
    await submitUpload();
    await advance(1000);

    await press('Retry ingestion');
    expect(
      screen.getByText(/Retry could not be queued: The result could not be confirmed/)
    ).toBeInTheDocument();
    await press('Retry ingestion');

    const [first, second] = api.requestsTo('post', RETRY_JOB).map(replayKey);
    expect(second).toBe(first);
    expect(
      screen.getByText(
        'Retry could not be queued: This import cannot be retried. Check the file and upload a corrected copy.'
      )
    ).toBeInTheDocument();
  });

  it('preserves progress through rate limiting and clears the warning on recovery', async () => {
    vi.spyOn(Math, 'random').mockReturnValue(0);
    api.on('get', JOB, inTurn(job('running'), refusal(429, 'Too many requests')));
    await submitUpload();
    await advance(1000);
    await advance(2000);
    expect(screen.getByText('Processing upload')).toBeInTheDocument();
    expect(screen.getByText(/Too many status requests/)).toBeInTheDocument();
    await advance(1599);
    expect(polls()).toHaveLength(2);
    api.on('get', JOB, job('completed'));
    await advance(1);
    expect(screen.getByText('Ingestion complete')).toBeInTheDocument();
    expect(screen.queryByText('Status unavailable')).not.toBeInTheDocument();
  });

  it.each([401, 403, 404])(
    'pauses %s until manual retry, including focus and visibility',
    async (status) => {
      api.on('get', JOB, refusal(status, 'Unavailable'));
      await submitUpload();
      await advance(1000);
      await act(async () => {
        window.dispatchEvent(new Event('focus'));
        document.dispatchEvent(new Event('visibilitychange'));
        window.dispatchEvent(new Event('online'));
        await vi.advanceTimersByTimeAsync(60000);
      });
      expect(polls()).toHaveLength(1);
      api.on('get', JOB, job('completed'));
      await press('Retry status');
      expect(screen.getByText('Ingestion complete')).toBeInTheDocument();
    }
  );

  it('stops after ten failed reads until a retry, which is disabled while it reads', async () => {
    vi.spyOn(Math, 'random').mockReturnValue(0);
    api.on('get', JOB, refusal(503, 'Unavailable'));
    await submitUpload();
    await advance(600000);
    expect(polls()).toHaveLength(10);
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      window.dispatchEvent(new Event('online'));
      await vi.advanceTimersByTimeAsync(3600000);
    });
    expect(polls()).toHaveLength(10);
    expect(
      screen.getByText(/^Status checks are unavailable\. Any displayed progress/)
    ).toBeInTheDocument();

    const read = deferredReply<IngestionJobDetail>();
    api.on('get', JOB, read.promise);
    await press('Retry status');
    expect(polls()).toHaveLength(11);
    expect(screen.getByRole('button', { name: 'Checking status…' })).toBeDisabled();
    read.resolve(job('completed'));
    await settle();
    expect(screen.getByText('Ingestion complete')).toBeInTheDocument();
  });
});
