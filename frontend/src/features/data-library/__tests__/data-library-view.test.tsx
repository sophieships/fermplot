import type { QueryClient } from '@tanstack/react-query';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import { ingestionJob, ingestionListItem } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type {
  IngestionJobDetail as IngestionJob,
  IngestionJobListItem,
} from '@/lib/api/endpoints/ingestions';
import { makeQueryClient } from '@/lib/query-client';
import DataLibraryView from '../data-library-view';

type Listing = ReturnType<typeof listing>;

let api: ReturnType<typeof stubApiFetch>;

const answerList = (...replies: Parameters<typeof inTurn<Listing>>) =>
  api.on('get', '/api/ingestions', inTurn(...replies));
const listReads = () => api.requestsTo('get', '/api/ingestions');
const listQueries = () => listReads().map(({ query }) => Object.fromEntries(query));
const answerDetail = (...replies: Parameters<typeof inTurn<IngestionJob>>) =>
  api.on('get', '/api/ingestions/{job_id}', inTurn(...replies));
const detailReads = () => api.requestsTo('get', '/api/ingestions/{job_id}');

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

const detail = (status: IngestionJobListItem['status']) =>
  ingestionJob({ filename: 'fedbatch.csv', status });

function renderView(search = '', queryClient?: QueryClient) {
  const url = search ? `/data-library?${search}` : '/data-library';
  return renderApp(<DataLibraryView />, { url, queryClient });
}

beforeEach(() => {
  api = stubApiFetch();
});

describe('DataLibraryView', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('lists each source with what it landed and the run it landed in', async () => {
    answerList(listing([job()]));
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
    answerList(listing([job()]));
    answerDetail(detail('completed'));
    const { router } = await renderView('ingestion=job-1', makeQueryClient());

    const dialog = await screen.findByRole('dialog', { name: 'fedbatch.csv' });
    expect(detailReads()[0].pathParams).toEqual({ job_id: 'job-1' });
    expect(within(dialog).getByText('Completed')).toBeInTheDocument();
    expect(within(dialog).getByRole('link', { name: 'Open run' })).toHaveAttribute(
      'href',
      '/runs/run-1'
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
    await waitFor(() => expect(router.state.location.href).toBe('/data-library'));

    answerDetail(detail('superseded'));
    await userEvent.click(screen.getByRole('link', { name: 'fedbatch.csv' }));
    const reopened = await screen.findByRole('dialog', { name: 'fedbatch.csv' });
    expect(await within(reopened).findByText('Superseded')).toBeInTheDocument();
  });

  it('refreshes the running ingestion in the dialog until it completes', async () => {
    vi.useFakeTimers();
    answerList(listing([]));
    answerDetail(detail('running'), detail('running'), detail('completed'));
    await renderView('ingestion=job-1');
    await act(async () => vi.advanceTimersByTimeAsync(0));

    const dialog = within(screen.getByRole('dialog', { name: 'fedbatch.csv' }));
    expect(dialog.getByText('Running')).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTimeAsync(1000));
    expect(detailReads()).toHaveLength(2);
    expect(dialog.getByText('Running')).toBeInTheDocument();

    await act(async () => vi.advanceTimersByTimeAsync(1999));
    expect(detailReads()).toHaveLength(2);
    await act(async () => vi.advanceTimersByTimeAsync(2));
    expect(dialog.getByText('Completed')).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTimeAsync(30000));
    expect(detailReads()).toHaveLength(3);
  });

  it('shows a hidden or deleted ingestion without retries or logging', async () => {
    vi.useFakeTimers();
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    answerList(listing([]));
    answerDetail(refusal(404, 'Not Found'));
    await renderView('ingestion=missing', makeQueryClient());
    await act(async () => vi.advanceTimersByTimeAsync(30000));

    const dialog = within(screen.getByRole('dialog', { name: 'Ingestion details' }));
    expect(dialog.getByRole('alert')).toHaveTextContent(
      'This ingestion is not visible in this workspace.'
    );
    expect(dialog.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    expect(detailReads()).toHaveLength(1);
    expect(logged).not.toHaveBeenCalled();
  });

  it('loads and edits a filename filter from the URL, returning to the first page', async () => {
    const filename = 'run_508066_pen810_gb01_r06.csv';
    api.on('get', '/api/ingestions', ({ query }) => {
      if (query.get('search') === 'pen810_gb01') return listing([job({ filename })]);
      const start = Number(query.get('offset'));
      return listing(pageOfJobs(start + 1), { total: 75, offset: start });
    });
    const { router } = await renderView('page=3&search=%20old%20');
    await screen.findByText('file-51.csv');
    const filter = screen.getByRole('searchbox', { name: 'Filter by filename' });
    expect(filter).toHaveValue(' old ');
    expect(listQueries()).toEqual([{ limit: '25', offset: '50', search: 'old' }]);

    fireEvent.change(filter, { target: { value: 'pen810_gb01' } });

    const ingestion = await screen.findByRole('link', { name: filename });
    expect(router.state.location.href).toBe('/data-library?search=pen810_gb01');
    expect(listQueries().at(-1)).toEqual({ limit: '25', offset: '0', search: 'pen810_gb01' });
    expect(ingestion).toHaveAttribute('href', '/data-library?search=pen810_gb01&ingestion=job-1');

    await userEvent.clear(filter);
    await waitFor(() => expect(router.state.location.href).toBe('/data-library'));
    expect(await screen.findByText('file-1.csv')).toBeInTheDocument();
  });

  it('sends a completed job that landed nothing to its mappings', async () => {
    answerList(listing([job({ row_count: 0 })]));
    await renderView();

    expect(await screen.findByRole('link', { name: /0 — review mappings/ })).toHaveAttribute(
      'href',
      '/runs/run-1?tab=mappings'
    );
  });

  it('shows each generation’s output and distinguishes assay counts', async () => {
    answerList(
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

  describe('paging the listing', () => {
    it('pushes the page it moves to onto the URL, so it can be linked to and walked back', async () => {
      answerList(listing(pageOfJobs(1), { total: 619 }));
      const { router } = await renderView();

      await screen.findByText('file-1.csv');
      await userEvent.click(screen.getByRole('button', { name: /Next/ }));

      await waitFor(() => expect(router.state.location.href).toBe('/data-library?page=2'));
      expect(router.history.length).toBe(2);
    });

    it('offers a way back when the URL asks for a page past the end', async () => {
      answerList(listing([], { total: 619, offset: 2450 }));
      const { router } = await renderView('page=99');

      expect(await screen.findByText(/Page 99 is past the end/)).toBeInTheDocument();
      expect(screen.queryByText(/Nothing ingested yet/)).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole('button', { name: 'Back to the first page' }));
      await waitFor(() => expect(router.state.location.href).toBe('/data-library'));
      expect(router.history.length).toBe(1);
    });
  });
});
