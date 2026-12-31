import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, inTurn, refusal } from '@/__tests__/fetch-stub';
import { runDetailFixture, runListItemFixture } from '@/__tests__/fixtures/run';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { renderApp } from '@/__tests__/test-app';
import {
  ingestionJob,
  ingestionListItem,
  ingestionResult,
} from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import { profileMatch } from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { IngestionJobListItem } from '@/lib/api/endpoints/ingestions';
import { makeQueryClient } from '@/lib/query-client';
import { selectFiles } from '../components/__tests__/file-upload-harness';
import { SourceProfileLine, UploadQueuedAlert } from '../components/upload-ingestion-outcome';
import UploadView from '../upload-view';
import { COUNT, JOB, LIMITS, settle, stubUploadApi, UPLOAD, uploads } from './upload-api';
import { plainUploadAccepted } from './upload-fixtures';

const JOBS = '/api/ingestions';

let api: ApiFetchStub;

const jobPage = (...jobs: IngestionJobListItem[]) => ({
  jobs,
  total: jobs.length,
  limit: 200,
  offset: 0,
  has_more: false,
});

async function renderView(role: 'viewer' | 'technician') {
  await renderApp(<UploadView />, { url: '/upload', auth: { role } });
  await settle();
}

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  api = stubUploadApi();
  api.on('get', JOBS, jobPage());
  api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId: 'w' }));
});

afterEach(() => {
  vi.useRealTimers();
});

describe('upload page by workspace role', () => {
  it('disables file selection for a viewer and says why', async () => {
    await renderView('viewer');

    expect(screen.getByRole('button', { name: 'Browse for files' })).toBeDisabled();
    expect(
      screen.getByText("You can see this workspace's uploads but not upload files.")
    ).toBeInTheDocument();

    const input = document.getElementById('file-browse-input') as HTMLInputElement;
    expect(input).toBeDisabled();
  });

  it('lets a technician choose a file', async () => {
    await renderView('technician');

    const input = document.getElementById('file-browse-input') as HTMLInputElement;
    expect(input).toBeEnabled();
    await selectFiles('data.csv');
    expect(screen.getByText('data.csv')).toBeInTheDocument();
  });
});

it('lets a technician send a selected file to an existing draft', async () => {
  const draft = runListItemFixture({
    id: plainUploadAccepted.run_id,
    name: 'Pilot draft',
    status: 'draft',
    timezone: 'Europe/London',
  });
  const older = runListItemFixture({
    name: draft.name,
    run_start_ts_utc: '2025-02-20T10:30:00Z',
    duration_hours: 48,
  });
  api.on('get', '/api/runs', { runs: [older, draft], total: 2, limit: 20, offset: 0 });
  api.on(
    'get',
    '/api/runs/{run_id}',
    runDetailFixture({
      id: draft.id,
      name: draft.name,
      timezone: draft.timezone,
      status: draft.status,
      has_curated_generation: false,
    })
  );
  api.on(
    'post',
    UPLOAD,
    inTurn(plainUploadAccepted, {
      ...plainUploadAccepted,
      job_id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
    })
  );
  api.on('get', JOB, () => new Promise(() => {}));
  await renderView('technician');
  await selectFiles('data.csv');
  fireEvent.click(screen.getByRole('button', { name: 'Choose existing run' }));
  const options = await screen.findAllByRole('radio', { name: 'Pilot draft' });
  expect(options[0]).toHaveAccessibleDescription(/Completed · Started .*2025.*48 h/);
  expect(options[1]).toHaveAccessibleDescription(/Draft · Created .*202[56]/);
  fireEvent.click(options[1]);
  fireEvent.click(screen.getByRole('button', { name: 'Use this run' }));
  expect(await screen.findByText('Upload to Pilot draft')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  await waitFor(() => expect(uploads(api)).toHaveLength(1));
  expect(uploads(api)[0].get('run_id')).toBe(draft.id);
  expect(uploads(api)[0].get('timezone')).toBe('Europe/London');
  expect(await screen.findByRole('button', { name: 'Choose existing run' })).toBeEnabled();
  await selectFiles('new.csv');
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  await waitFor(() => expect(uploads(api)).toHaveLength(2));
  expect(uploads(api)[1].has('run_id')).toBe(false);
});

it('keeps a file through a failed refresh and pauses if the linked draft gained readings', async () => {
  const run = runDetailFixture({ id: plainUploadAccepted.run_id, has_curated_generation: false });
  api.on(
    'get',
    '/api/runs/{run_id}',
    inTurn(run, refusal(503, 'Offline'), { ...run, has_curated_generation: true })
  );
  api.on('get', JOB, () => new Promise(() => {}));
  const { queryClient } = await renderApp(<UploadView />, {
    url: `/upload?run_id=${run.id}`,
    auth: { role: 'technician' },
  });
  await screen.findByRole('heading', { name: 'Upload to Run A' });
  expect(screen.getByLabelText('Browse for files')).not.toHaveAttribute('multiple');
  await selectFiles('one.csv', 'two.csv');
  expect(screen.getByText('Select one file at a time for this run.')).toBeVisible();
  await selectFiles('data.csv');
  await act(() => queryClient.refetchQueries({ queryKey: ['upload-run'] }));
  expect(screen.getByText('data.csv')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  expect(await screen.findByText('Already has readings')).toBeVisible();
  expect(uploads(api)).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  expect(await screen.findByRole('button', { name: 'Choose existing run' })).toBeEnabled();
  expect(uploads(api)[0].get('run_id')).toBe(run.id);
  expect(screen.queryByText('Already has readings')).toBeNull();
  expect(screen.getByLabelText('Browse for files')).toHaveAttribute('multiple');
});

it('lists the upload extensions and size limit from the server', async () => {
  api.on('get', LIMITS, {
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
  await renderView('viewer');

  expect(await screen.findByText(/up to 32 MiB\./)).toHaveTextContent(
    '.csv, .tsv, .txt, .xlsx (reviewed layout), Specified schema (.csv, .xlsx), .zip (ambr 250 station), ' +
      'Cedex Bio HT export (.txt), Vi-CELL XR report (.txt), ' +
      'NucleoView NC-200 report (.csv, .dat), up to 32 MiB.'
  );
});

it('shows why recent uploads failed to load and retries them', async () => {
  api.on('get', JOBS, ({ query }) =>
    query.has('origin') ? jobPage() : refusal(500, 'Ingestions unreachable')
  );
  await renderView('viewer');

  expect(await screen.findByText('Ingestions unreachable')).toBeInTheDocument();
  api.on('get', JOBS, jobPage());
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(screen.queryByText('Ingestions unreachable')).toBeNull());
});

it('finds an upload still in flight after a reload and follows it to its result', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const job = {
    id: 'job-1',
    data_source_id: 'source-1',
    run_id: 'run-1',
    created_at: '2026-10-22T00:00:00Z',
  };
  api.on('get', JOBS, ({ query }) =>
    query.has('origin')
      ? jobPage(
          ingestionListItem({ ...job, status: 'running', run_name: 'Run 1', filename: 'data.csv' })
        )
      : jobPage()
  );
  api.on(
    'get',
    JOB,
    ingestionJob({
      ...job,
      status: 'completed',
      result: ingestionResult({
        data_revision: '2',
        rows_processed: 42,
        columns_detected: ['od600'],
      }),
    })
  );
  await renderView('viewer');

  expect(await screen.findByText(/data\.csv is safely stored/)).toBeInTheDocument();
  const open = api.requestsTo('get', JOBS).find(({ query }) => query.has('origin'));
  expect(open?.query.toString()).toBe(
    'origin=upload&started_by_me=true&status=pending&status=running&limit=200'
  );
  await act(async () => vi.advanceTimersByTimeAsync(1000));
  expect(await screen.findByText('Ingestion complete')).toBeInTheDocument();
  expect(screen.getByText('42')).toBeInTheDocument();
  expect(api.lastRequest('get', JOB).pathParams).toEqual({ job_id: 'job-1' });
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

it('counts the staged files again for the next outcome, after one was consumed', async () => {
  const profile = profileMatch('exact').profile;
  const outcomes = (second: boolean) => (
    <>
      <SourceProfileLine profile={profile} />
      {second && <SourceProfileLine profile={profile} />}
    </>
  );
  api.on('get', COUNT, { count: 2 });
  const view = await renderApp(outcomes(false), { queryClient: makeQueryClient() });
  await screen.findByText('· 2 staged files match');

  api.on('get', COUNT, { count: 1 });
  await act(async () => view.rerender(outcomes(true)));

  expect(await screen.findAllByText('· 1 staged file matches')).toHaveLength(2);
  expect(screen.queryByText('· 2 staged files match')).toBeNull();
});

it('shows an unrecognized ingestion job status without labeling it queued', async () => {
  const detail = ingestionJob({ status: 'running', current_step: null });
  Reflect.set(detail, 'status', 'paused_for_review');
  await renderApp(
    <UploadQueuedAlert
      acceptedUpload={{
        job_id: plainUploadAccepted.job_id,
        filename: plainUploadAccepted.filename,
        status: 'pending',
        run: plainUploadAccepted,
        destination: null,
        place: null,
      }}
      jobDetail={detail}
    />
  );

  expect(screen.getByText('Upload status unavailable')).toBeVisible();
  expect(screen.getByText('Unknown')).toBeVisible();
  expect(screen.getByText('Step unavailable')).toBeVisible();
  expect(screen.queryByText('Waiting for a worker')).toBeNull();
});

it('uses the same job status for a drop row and its recent upload', async () => {
  api.on('get', JOBS, ({ query }) =>
    query.has('origin')
      ? jobPage()
      : jobPage(
          ingestionListItem({
            id: plainUploadAccepted.job_id ?? '',
            status: 'completed',
            filename: 'R1.csv',
          })
        )
  );
  await renderView('technician');
  await selectFiles('R1.csv', 'copy.csv');
  fireEvent.click(await screen.findByRole('button', { name: 'Confirm runs and import 1 file' }));
  await waitFor(() => expect(screen.getAllByText('Completed')).toHaveLength(2));
  expect(api.requestsTo('get', JOB)).toHaveLength(0);
});
