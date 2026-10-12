import { createTestQueryClient } from '@/__tests__/query-client';
import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { IngestionJobListItem } from '@/lib/validation/ingestion.schema';
import DataLibraryView from '../data-library-view';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const mocks = vi.hoisted(() => ({
  searchParams: new URLSearchParams(),
  replace: vi.fn(),
  push: vi.fn(),
}));

vi.mock('@/lib/api/endpoints/ingestions', () => ({ ingestionsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>);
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
  const client = createTestQueryClient();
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
    listIngestions.mockResolvedValue(listing([job()]));
    renderView();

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
    renderView();

    expect(await screen.findByText('fedbatch.csv')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Fed-batch 12' })).toHaveAttribute(
      'href',
      '/runs/run-1'
    );
    expect(screen.getByText('1,204 rows')).toBeInTheDocument();
    expect(screen.getByText('4.0 KB')).toBeInTheDocument();
  });

  it('sends a completed job that landed nothing to its mappings', async () => {
    listIngestions.mockResolvedValue(listing([job({ row_count: 0 })]));
    renderView();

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
    renderView();
    expect(await screen.findByText('1,204 rows')).toBeInTheDocument();
    expect(screen.getByText('17 rows')).toBeInTheDocument();
    expect(screen.getByText('0 rows')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /review mappings/ })).not.toBeInTheDocument();
    expect(screen.getByText('3 samples · 8 results')).toBeInTheDocument();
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

    expect(await screen.findByText('Status unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry status' })).toBeInTheDocument();
  });

  describe('paging the listing', () => {
    it('says how many ingestions there are, not just how many fit on a page', async () => {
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
      mocks.searchParams = new URLSearchParams('page=99');
      listIngestions.mockResolvedValue(listing([], { total: 619, offset: 2450 }));
      renderView();

      expect(await screen.findByText(/Page 99 is past the end/)).toBeInTheDocument();
      expect(screen.queryByText(/Nothing ingested yet/)).not.toBeInTheDocument();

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
