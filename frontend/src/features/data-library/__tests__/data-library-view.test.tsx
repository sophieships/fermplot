import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { IngestionJobListItem } from '@/lib/validation/ingestion.schema';
import DataLibraryView from '../data-library-view';

const mocks = vi.hoisted(() => ({
  searchParams: new URLSearchParams(),
  replace: vi.fn(),
  push: vi.fn(),
}));

vi.mock('@/lib/api/endpoints/ingestions', () => ({ ingestionsAPI: { list: vi.fn() } }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
}));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mocks.push, replace: mocks.replace }),
  usePathname: () => '/data-library',
  useSearchParams: () => mocks.searchParams,
}));

const { ingestionsAPI } = await import('@/lib/api/endpoints/ingestions');
const listIngestions = vi.mocked(ingestionsAPI.list);

function job(overrides: Partial<IngestionJobListItem> = {}): IngestionJobListItem {
  return {
    id: 'job-1',
    data_source_id: 'source-1',
    status: 'completed',
    current_step: null,
    created_at: '2026-08-20T09:00:00Z',
    completed_at: '2026-08-20T09:01:00Z',
    run_id: 'run-1',
    run_name: 'Fed-batch 12',
    filename: 'fedbatch.csv',
    file_size_bytes: 4096,
    row_count: 1204,
    ...overrides,
  };
}

function listing(
  jobs: IngestionJobListItem[],
  overrides: { total?: number; offset?: number } = {}
) {
  const total = overrides.total ?? jobs.length;
  const offset = overrides.offset ?? 0;
  return { jobs, total, limit: 25, offset, has_more: offset + jobs.length < total };
}

/** A full page of distinguishable jobs, so paging is visible in the rendered rows. */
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

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <DataLibraryView />
    </QueryClientProvider>
  );
}

describe('DataLibraryView', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.searchParams = new URLSearchParams();
  });

  it('names the page and reaches the metric library, instead of promising a feature', async () => {
    // The route shipped a "Coming Soon" placeholder into a live beta, with the metric
    // catalog reachable only through a button on it.
    listIngestions.mockResolvedValue(listing([job()]));
    renderView();

    expect(screen.getByRole('heading', { name: 'Data Library' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Metric library/ })).toHaveAttribute(
      'href',
      '/data-library/metrics'
    );
    expect(screen.queryByText(/Coming Soon/i)).not.toBeInTheDocument();
    await screen.findByRole('link', { name: 'Fed-batch 12' });
  });

  it('lists each source with what it landed and the run it landed in', async () => {
    listIngestions.mockResolvedValue(listing([job()]));
    renderView();

    expect(await screen.findByText('fedbatch.csv')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Fed-batch 12' })).toHaveAttribute(
      'href',
      '/runs/run-1'
    );
    expect(screen.getByText('1,204')).toBeInTheDocument();
    expect(screen.getByText('4.0 KB')).toBeInTheDocument();
  });

  it('sends a completed job that landed nothing to its mappings', async () => {
    // "Completed" with zero rows means the columns never resolved to metrics, and the
    // Mappings tab is where that is fixed.
    listIngestions.mockResolvedValue(listing([job({ row_count: 0 })]));
    renderView();

    expect(await screen.findByRole('link', { name: /0 — review mappings/ })).toHaveAttribute(
      'href',
      '/runs/run-1?tab=mappings'
    );
  });

  it('offers the upload path when nothing has been ingested', async () => {
    listIngestions.mockResolvedValue(listing([]));
    renderView();

    expect(await screen.findByText(/Nothing ingested yet/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Upload a file' })).toHaveAttribute('href', '/upload');
  });

  it('offers a retry rather than an empty table when the listing fails', async () => {
    listIngestions.mockRejectedValue(new Error('Ingestions unreachable'));
    renderView();

    expect(await screen.findByText('Data sources could not load.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
  });

  describe('paging the listing', () => {
    it('says how many ingestions there are, not just how many fit on a page', async () => {
      // The page showed the newest 25 of 619 and said nothing about the rest (#535).
      listIngestions.mockResolvedValue(listing(pageOfJobs(1), { total: 619 }));
      renderView();

      expect(await screen.findByText('619 ingestions, newest first')).toBeInTheDocument();
      expect(screen.getByText('Page 1 of 25')).toBeInTheDocument();
    });

    it('counts a lone ingestion in the singular', async () => {
      listIngestions.mockResolvedValue(listing([job()]));
      renderView();

      expect(await screen.findByText('1 ingestion, newest first')).toBeInTheDocument();
    });

    it('asks the server for the page the URL names', async () => {
      mocks.searchParams = new URLSearchParams('page=3');
      listIngestions.mockResolvedValue(listing(pageOfJobs(51), { total: 619, offset: 50 }));
      renderView();

      await screen.findByText('file-51.csv');
      expect(listIngestions).toHaveBeenCalledWith({ limit: 25, offset: 50 }, expect.anything());
      expect(screen.getByText('Page 3 of 25')).toBeInTheDocument();
    });

    // Pushed, not replaced: the page has to be linkable *and* walkable with the back
    // button, which a replaced entry is not (#538).
    it('pushes the page it moves to onto the URL, so it can be linked to and walked back', async () => {
      listIngestions.mockResolvedValue(listing(pageOfJobs(1), { total: 619 }));
      renderView();

      await screen.findByText('file-1.csv');
      await userEvent.click(screen.getByRole('button', { name: /Next/ }));

      expect(mocks.push).toHaveBeenCalledWith('/data-library?page=2');
      expect(mocks.replace).not.toHaveBeenCalled();
    });

    it('drops the parameter rather than writing page=1, and keeps the rest of the query', async () => {
      mocks.searchParams = new URLSearchParams('page=2&tab=sources');
      listIngestions.mockResolvedValue(listing(pageOfJobs(26), { total: 619, offset: 25 }));
      renderView();

      await screen.findByText('file-26.csv');
      await userEvent.click(screen.getByRole('button', { name: /Previous/ }));

      expect(mocks.push).toHaveBeenCalledWith('/data-library?tab=sources');
    });

    it('offers a way back when the URL asks for a page past the end', async () => {
      // A stale or hand-edited ?page= returns no rows against a non-zero total; the
      // "nothing ingested yet" copy would be a lie.
      mocks.searchParams = new URLSearchParams('page=99');
      listIngestions.mockResolvedValue(listing([], { total: 619, offset: 2450 }));
      renderView();

      expect(await screen.findByText(/Page 99 is past the end/)).toBeInTheDocument();
      expect(screen.queryByText(/Nothing ingested yet/)).not.toBeInTheDocument();

      // Recovery, not a page move: replaced, so Back does not lead straight back to the
      // page that showed nothing.
      await userEvent.click(screen.getByRole('button', { name: 'Back to the first page' }));
      expect(mocks.replace).toHaveBeenCalledWith('/data-library');
      expect(mocks.push).not.toHaveBeenCalled();
    });

    it('treats a page number that is not one as page 1', async () => {
      mocks.searchParams = new URLSearchParams('page=-4');
      listIngestions.mockResolvedValue(listing(pageOfJobs(1), { total: 619 }));
      renderView();

      await screen.findByText('file-1.csv');
      expect(listIngestions).toHaveBeenCalledWith({ limit: 25, offset: 0 }, expect.anything());
    });

    it('leaves out the controls when everything fits on one page', async () => {
      listIngestions.mockResolvedValue(listing([job()]));
      renderView();

      await screen.findByText('fedbatch.csv');
      expect(
        screen.queryByRole('navigation', { name: 'Data source pages' })
      ).not.toBeInTheDocument();
    });
  });
});
