import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import {
  ingestionJob,
  ingestionListItem,
  ingestionResult,
} from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { IngestionJobListItem } from '@/lib/api/endpoints/ingestions';
import { APIError } from '@/lib/api/errors';
import * as errorUtils from '@/lib/error-utils';
import { makeQueryClient } from '@/lib/query-client';
import DataLibraryView from '../data-library-view';

vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({ ingestionsAPI: { list: vi.fn(), get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));

const { ingestionsAPI } = await import('@/lib/api/endpoints/ingestions');
const getIngestion = vi.mocked(ingestionsAPI.get);
const listIngestions = vi.mocked(ingestionsAPI.list);

function job(overrides: Partial<IngestionJobListItem> = {}): IngestionJobListItem {
  return ingestionListItem({
    status: 'completed',
    created_at: '2026-08-20T09:00:00Z',
    completed_at: '2026-08-20T09:01:00Z',
    run_name: 'Fed-batch 12',
    filename: 'fedbatch.csv',
    file_size_bytes: 4096,
    row_count: 1204,
    ...overrides,
  });
}

function listing(
  jobs: IngestionJobListItem[],
  overrides: { total?: number; offset?: number } = {}
) {
  const total = overrides.total ?? jobs.length;
  const offset = overrides.offset ?? 0;
  return { jobs, total, limit: 25, offset, has_more: offset + jobs.length < total };
}

function pageOfJobs(startIndex: number): IngestionJobListItem[] {
  return Array.from({ length: 25 }, (_, i) =>
    job({
      id: `job-${startIndex + i}`,
      filename: `file-${startIndex + i}.csv`,
      run_name: `Run ${startIndex + i}`,
      run_id: `run-${startIndex + i}`,
    })
  );
}

function detail(status: IngestionJobListItem['status']) {
  return {
    ...ingestionJob({ filename: 'fedbatch.csv', status }),
    step_details: {},
    retry_allowed: false,
    result: null,
  };
}

function renderView(search = '', client = createTestQueryClient()) {
  return renderAt(
    search ? `/data-library?${search}` : '/data-library',
    <QueryClientProvider client={client}>
      <DataLibraryView />
    </QueryClientProvider>
  );
}

describe('DataLibraryView', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('names the page and reaches the metric library, instead of promising a feature', async () => {
    listIngestions.mockResolvedValue(listing([job()]));
    await renderView();

    expect(screen.getByRole('heading', { name: 'Data library' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Metric library/ })).toHaveAttribute(
      'href',
      '/data-library/metrics'
    );
    expect(screen.queryByText(/Coming Soon/i)).not.toBeInTheDocument();
    await screen.findByRole('link', { name: 'Fed-batch 12' });
  });

  it('lists each source with what it landed and the run it landed in', async () => {
    listIngestions.mockResolvedValue(listing([job()]));
    await renderView();

    expect(await screen.findByText('fedbatch.csv')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Fed-batch 12' })).toHaveAttribute(
      'href',
      '/runs/run-1'
    );
    expect(screen.getByText('1,204 rows')).toBeInTheDocument();
    expect(screen.getByText('4.0 KiB')).toBeInTheDocument();
  });

  it('opens the ingestion named in the URL, links to its run and refreshes on reopening', async () => {
    listIngestions.mockResolvedValue(listing([job()]));
    getIngestion.mockResolvedValue(detail('completed'));
    const { router } = await renderView('ingestion=job-1', makeQueryClient());

    const dialog = await screen.findByRole('dialog', { name: 'fedbatch.csv' });
    expect(getIngestion).toHaveBeenCalledWith('job-1', expect.anything());
    expect(within(dialog).getByText('Completed')).toBeInTheDocument();
    expect(within(dialog).getByRole('link', { name: 'Open run' })).toHaveAttribute(
      'href',
      '/runs/run-1'
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(router.state.location.href).toBe('/data-library'));

    getIngestion.mockResolvedValue(detail('superseded'));
    await userEvent.click(screen.getByRole('link', { name: 'fedbatch.csv' }));
    const reopened = await screen.findByRole('dialog', { name: 'fedbatch.csv' });
    expect(await within(reopened).findByText('Superseded')).toBeInTheDocument();
  });

  it('shows the Excel row note in the detail dialog for a completed file', async () => {
    listIngestions.mockResolvedValue(listing([]));
    getIngestion.mockResolvedValue({
      ...detail('completed'),
      filename: 'planned.xlsx',
      result: ingestionResult({ filename: 'planned.xlsx', excel_time_rows: [3, 4] }),
    });
    await renderView('ingestion=job-1');

    const dialog = await screen.findByRole('dialog', { name: 'planned.xlsx' });
    const note = within(dialog).getByText(/less than 1 millisecond apart/);
    expect(note).toHaveTextContent('Rows 3 and 4');
    expect(note).toHaveTextContent('CSV or ISO-8601 text');
  });

  it('refreshes the running ingestion in the dialog until it completes', async () => {
    vi.useFakeTimers();
    listIngestions.mockResolvedValue(listing([]));
    getIngestion
      .mockResolvedValueOnce(detail('running'))
      .mockResolvedValueOnce(detail('running'))
      .mockResolvedValue(detail('completed'));
    await renderView('ingestion=job-1');
    await act(async () => vi.advanceTimersByTimeAsync(0));

    const dialog = within(screen.getByRole('dialog', { name: 'fedbatch.csv' }));
    expect(dialog.getByText('Running')).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTimeAsync(1000));
    expect(getIngestion).toHaveBeenCalledTimes(2);
    expect(dialog.getByText('Running')).toBeInTheDocument();

    await act(async () => vi.advanceTimersByTimeAsync(1999));
    expect(getIngestion).toHaveBeenCalledTimes(2);
    await act(async () => vi.advanceTimersByTimeAsync(2));
    expect(dialog.getByText('Completed')).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTimeAsync(30000));
    expect(getIngestion).toHaveBeenCalledTimes(3);
  });

  it('shows a hidden or deleted ingestion without retries or logging', async () => {
    vi.useFakeTimers();
    const logError = vi.spyOn(errorUtils, 'logError').mockImplementation(() => undefined);
    listIngestions.mockResolvedValue(listing([]));
    getIngestion.mockRejectedValue(new APIError(404, 'Not Found'));
    await renderView('ingestion=missing', makeQueryClient());
    await act(async () => vi.advanceTimersByTimeAsync(30000));

    const dialog = within(screen.getByRole('dialog', { name: 'Ingestion details' }));
    expect(dialog.getByRole('alert')).toHaveTextContent(
      'This ingestion is not visible in this workspace.'
    );
    expect(dialog.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    expect(getIngestion).toHaveBeenCalledTimes(1);
    expect(logError).not.toHaveBeenCalled();
  });

  it('loads and edits a filename filter from the URL, returning to the first page', async () => {
    const filename = 'run_508066_pen810_gb01_r06.csv';
    listIngestions.mockImplementation(async ({ search, offset } = {}) => {
      if (search === 'pen810_gb01') return listing([job({ filename })]);
      const start = offset ?? 0;
      return listing(pageOfJobs(start + 1), { total: 75, offset: start });
    });
    const { router } = await renderView('page=3&search=%20old%20');
    await screen.findByText('file-51.csv');
    const filter = screen.getByRole('searchbox', { name: 'Filter by filename' });
    expect(filter).toHaveValue(' old ');
    expect(listIngestions).toHaveBeenCalledWith(
      { limit: 25, offset: 50, search: 'old' },
      expect.anything()
    );

    fireEvent.change(filter, { target: { value: 'pen810_gb01' } });

    const ingestion = await screen.findByRole('link', { name: filename });
    expect(router.state.location.href).toBe('/data-library?search=pen810_gb01');
    expect(listIngestions).toHaveBeenLastCalledWith(
      { limit: 25, offset: 0, search: 'pen810_gb01' },
      expect.anything()
    );
    expect(ingestion).toHaveAttribute('href', '/data-library?search=pen810_gb01&ingestion=job-1');

    await userEvent.clear(filter);
    await waitFor(() => expect(router.state.location.href).toBe('/data-library'));
    expect(await screen.findByText('file-1.csv')).toBeInTheDocument();
  });

  it('sends a completed job that landed nothing to its mappings', async () => {
    listIngestions.mockResolvedValue(listing([job({ row_count: 0 })]));
    await renderView();

    expect(await screen.findByRole('link', { name: /0 — review mappings/ })).toHaveAttribute(
      'href',
      '/runs/run-1?tab=mappings'
    );
  });

  it('shows each generation’s output and distinguishes assay counts', async () => {
    listIngestions.mockResolvedValue(
      listing([
        job({ id: 'old', status: 'superseded', row_count: 1204 }),
        job({ id: 'new', row_count: 17 }),
        job({ id: 'failed', status: 'failed', row_count: 0 }),
        job({ id: 'assay', row_count: null, samples_created: 3, assay_results_created: 8 }),
      ])
    );
    await renderView();
    expect(await screen.findByText('1,204 rows')).toBeInTheDocument();
    expect(screen.getByText('17 rows')).toBeInTheDocument();
    expect(screen.getByText('0 rows')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /review mappings/ })).not.toBeInTheDocument();
    expect(screen.getByText('3 samples · 8 results')).toBeInTheDocument();
  });

  it('labels each job with its state', async () => {
    listIngestions.mockResolvedValue(
      listing([
        job({ id: 'waiting', run_name: 'Run waiting', status: 'pending' }),
        job({ id: 'working', run_name: 'Run working', status: 'running' }),
        job({ id: 'broken', run_name: 'Run broken', status: 'failed' }),
        job({ id: 'dropped', run_name: 'Run dropped', status: 'dead_letter' }),
        job({ id: 'replaced', run_name: 'Run replaced', status: 'superseded' }),
      ])
    );
    await renderView();
    expect(await screen.findByRole('row', { name: /Run waiting/ })).toHaveTextContent('Pending');
    expect(screen.getByRole('row', { name: /Run working/ })).toHaveTextContent('Running');
    expect(screen.getByRole('row', { name: /Run broken/ })).toHaveTextContent('Failed');
    expect(screen.getByRole('row', { name: /Run dropped/ })).toHaveTextContent('Failed');
    expect(screen.getByRole('row', { name: /Run replaced/ })).toHaveTextContent('Superseded');
  });

  it('offers the upload path when nothing has been ingested', async () => {
    listIngestions.mockResolvedValue(listing([]));
    await renderView();

    expect(await screen.findByText(/Nothing ingested yet/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Upload a file' })).toHaveAttribute('href', '/upload');
  });

  it('offers a retry rather than an empty table when the listing fails', async () => {
    listIngestions.mockRejectedValue(new Error('Ingestions unreachable'));
    await renderView();

    expect(await screen.findByText('Ingestions unreachable')).toBeInTheDocument();
    expect(screen.queryByText('Status unavailable')).not.toBeInTheDocument();

    listIngestions.mockResolvedValue(listing([job()]));
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('fedbatch.csv')).toBeInTheDocument();
  });

  it('stops after ten failed reads until a retry, which is disabled while it reads', async () => {
    vi.useFakeTimers();
    vi.spyOn(Math, 'random').mockReturnValue(0);
    listIngestions
      .mockResolvedValueOnce(listing([job({ status: 'running' })]))
      .mockRejectedValue(new APIError(503, 'Unavailable'));
    await renderView();
    await act(async () => vi.advanceTimersByTimeAsync(600000));
    expect(listIngestions).toHaveBeenCalledTimes(11);
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      window.dispatchEvent(new Event('online'));
      await vi.advanceTimersByTimeAsync(3600000);
    });
    expect(listIngestions).toHaveBeenCalledTimes(11);

    let finishRead: (value: ReturnType<typeof listing>) => void = () => undefined;
    listIngestions.mockImplementation(() => new Promise((resolve) => (finishRead = resolve)));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Retry status' }));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(listIngestions).toHaveBeenCalledTimes(12);
    expect(screen.getByRole('button', { name: 'Checking status…' })).toBeDisabled();
    await act(async () => {
      finishRead(listing([job()]));
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByText('1,204 rows')).toBeInTheDocument();
    expect(screen.queryByText('Status unavailable')).not.toBeInTheDocument();
  });

  describe('paging the listing', () => {
    it('says how many ingestions there are, not just how many fit on a page', async () => {
      listIngestions.mockResolvedValue(listing(pageOfJobs(1), { total: 619 }));
      await renderView();

      expect(await screen.findByText('619 ingestions, newest first')).toBeInTheDocument();
      expect(screen.getByText('Page 1 of 25')).toBeInTheDocument();
    });

    it('counts a lone ingestion in the singular', async () => {
      listIngestions.mockResolvedValue(listing([job()]));
      await renderView();

      expect(await screen.findByText('1 ingestion, newest first')).toBeInTheDocument();
    });

    it('asks the server for the page the URL names', async () => {
      listIngestions.mockResolvedValue(listing(pageOfJobs(51), { total: 619, offset: 50 }));
      await renderView('page=3');

      await screen.findByText('file-51.csv');
      expect(listIngestions).toHaveBeenCalledWith({ limit: 25, offset: 50 }, expect.anything());
      expect(screen.getByText('Page 3 of 25')).toBeInTheDocument();
    });

    it('pushes the page it moves to onto the URL, so it can be linked to and walked back', async () => {
      listIngestions.mockResolvedValue(listing(pageOfJobs(1), { total: 619 }));
      const { router } = await renderView();

      await screen.findByText('file-1.csv');
      await userEvent.click(screen.getByRole('button', { name: /Next/ }));

      await waitFor(() => expect(router.state.location.href).toBe('/data-library?page=2'));
      expect(router.history.length).toBe(2);
    });

    it('drops the parameter rather than writing page=1, and keeps the rest of the query', async () => {
      listIngestions.mockResolvedValue(listing(pageOfJobs(26), { total: 619, offset: 25 }));
      const { router } = await renderView('page=2&tab=sources');

      await screen.findByText('file-26.csv');
      await userEvent.click(screen.getByRole('button', { name: /Previous/ }));

      await waitFor(() => expect(router.state.location.href).toBe('/data-library?tab=sources'));
      expect(router.history.length).toBe(2);
    });

    it('offers a way back when the URL asks for a page past the end', async () => {
      listIngestions.mockResolvedValue(listing([], { total: 619, offset: 2450 }));
      const { router } = await renderView('page=99');

      expect(await screen.findByText(/Page 99 is past the end/)).toBeInTheDocument();
      expect(screen.queryByText(/Nothing ingested yet/)).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole('button', { name: 'Back to the first page' }));
      await waitFor(() => expect(router.state.location.href).toBe('/data-library'));
      expect(router.history.length).toBe(1);
    });

    it('treats a page number that is not one as page 1', async () => {
      listIngestions.mockResolvedValue(listing(pageOfJobs(1), { total: 619 }));
      await renderView('page=-4');

      await screen.findByText('file-1.csv');
      expect(listIngestions).toHaveBeenCalledWith({ limit: 25, offset: 0 }, expect.anything());
    });

    it('leaves out the controls when everything fits on one page', async () => {
      listIngestions.mockResolvedValue(listing([job()]));
      await renderView();

      await screen.findByText('fedbatch.csv');
      expect(
        screen.queryByRole('navigation', { name: 'Data source pages' })
      ).not.toBeInTheDocument();
    });
  });
});

it('shows an unknown status alongside the uploaded file', async () => {
  const item = job();
  Reflect.set(item, 'status', '__proto__');
  listIngestions.mockResolvedValue(listing([item]));

  await renderView();

  const row = await screen.findByRole('row', { name: /fedbatch\.csv/i });
  expect(within(row).getByText('Unknown')).toBeVisible();
});
