import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { IngestionJobListItem } from '@/lib/validation/ingestion.schema';
import DataLibraryView from '../data-library-view';

vi.mock('@/lib/api/endpoints/ingestions', () => ({ ingestionsAPI: { list: vi.fn() } }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace' }),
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

function listing(jobs: IngestionJobListItem[]) {
  return { jobs, total: jobs.length, limit: 25, offset: 0, has_more: false };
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
});
