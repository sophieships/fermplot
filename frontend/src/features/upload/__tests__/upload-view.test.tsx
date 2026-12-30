import { act, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub } from '@/__tests__/fetch-stub';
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
import { SourceProfileLine } from '../components/upload-ingestion-outcome';
import UploadView from '../upload-view';
import { COUNT, JOB, settle, stubUploadApi } from './upload-api';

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
