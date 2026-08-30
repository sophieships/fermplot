import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { RunStatus } from '@/features/runs/types';
import { APIError } from '@/lib/api/errors';
import type { RequestConfig } from '@/lib/api/types';
import type { RunDetail } from '@/lib/validation/runs.schema';
import RunDetailPage from '../page';

const runId = 'run-a';

const state = vi.hoisted(() => ({
  search: '',
  replace: vi.fn(),
  push: vi.fn(),
  get: vi.fn(),
  getEvents: vi.fn(),
  listAnalysisRuns: vi.fn(),
  derivedMetrics: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useParams: () => ({ id: 'run-a' }),
  usePathname: () => '/runs/run-a',
  useRouter: () => ({ push: state.push, replace: state.replace }),
  useSearchParams: () => new URLSearchParams(state.search),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    get: state.get,
    // The run-detail hook reads conditionally; delegate to the `get` stub these tests drive.
    getConditional: vi.fn(async (id: string, _etag?: string, config?: RequestConfig) => ({
      notModified: false as const,
      data: await state.get(id, config),
      etag: undefined,
    })),
    getEvents: state.getEvents,
  },
}));
vi.mock('@/lib/api/endpoints/analysis', () => ({
  analysisAPI: {
    list: state.listAnalysisRuns,
    derivedMetrics: state.derivedMetrics,
    create: vi.fn(),
    recompute: vi.fn(),
  },
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'principal:workspace',
    principal: { active_workspace: { role: 'scientist' } },
  }),
}));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));

function run(): RunDetail {
  return {
    id: runId,
    name: 'Run A',
    status: RunStatus.COMPLETED,
    data_revision: '0',
    created_at: '2026-08-17T00:00:00Z',
    updated_at: '2026-08-17T00:00:00Z',
    run_metadata: {},
  };
}

function analysisRun() {
  return {
    id: 'analysis-1',
    run_id: runId,
    analysis_type: 'growth_rate',
    method_version: 'growth_rate.v2',
    quality_filter: ['good', 'suspect'],
    warnings: null,
    status: 'completed',
    created_at: '2026-08-16T09:00:00Z',
    created_by: 'scientist',
  };
}

function renderPage(): RenderResult {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<RunDetailPage />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

describe('run detail tab addressing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    state.search = '';
    state.get.mockResolvedValue(run());
    state.getEvents.mockResolvedValue({ run_id: runId, events: [], total: 0 });
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [analysisRun()],
      total: 1,
      limit: 20,
      offset: 0,
      has_more: false,
    });
    state.derivedMetrics.mockResolvedValue({
      run_id: runId,
      requested_quality_filter: ['good', 'suspect'],
      metrics: [],
      total: 0,
    });
  });

  it('opens the tab named in the URL', async () => {
    state.search = 'tab=analysis';
    renderPage();

    expect(await screen.findByTestId('run-analysis-tab')).toBeInTheDocument();
    await waitFor(() =>
      expect(state.derivedMetrics).toHaveBeenCalledWith(runId, { quality: 'good,suspect' })
    );
  });

  it('falls back to the overview for a tab name it does not know', async () => {
    state.search = 'tab=not-a-tab';
    renderPage();

    expect(await screen.findByTestId('latest-analysis-summary')).toBeInTheDocument();
    expect(screen.queryByTestId('run-analysis-tab')).not.toBeInTheDocument();
  });

  it('writes the selected tab into the URL', async () => {
    renderPage();
    await screen.findByTestId('run-detail-title');

    await userEvent.click(screen.getByRole('tab', { name: 'Analysis' }));

    expect(state.replace).toHaveBeenCalledWith(`/runs/${runId}?tab=analysis`);
  });

  it('drops the tab parameter when the default tab is selected', async () => {
    state.search = 'tab=analysis';
    renderPage();
    await screen.findByTestId('run-detail-title');

    await userEvent.click(screen.getByRole('tab', { name: 'Overview' }));

    expect(state.replace).toHaveBeenCalledWith(`/runs/${runId}`);
  });

  it('keeps query parameters it does not own', async () => {
    state.search = 'foo=bar';
    renderPage();
    await screen.findByTestId('run-detail-title');

    await userEvent.click(screen.getByRole('tab', { name: 'Analysis' }));

    expect(state.replace).toHaveBeenCalledWith(`/runs/${runId}?foo=bar&tab=analysis`);
  });

  it('switches the rendered panel when the URL changes', async () => {
    // The panel is driven by the URL, so this is the assertion that would fail if the active
    // tab were frozen at mount: clicking writes `?tab=`, and the next render must follow it.
    const view = renderPage();
    expect(await screen.findByTestId('latest-analysis-summary')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('tab', { name: 'Analysis' }));
    state.search = 'tab=analysis';
    view.rerender(<RunDetailPage />);

    expect(await screen.findByTestId('run-analysis-tab')).toBeInTheDocument();
    expect(screen.queryByTestId('latest-analysis-summary')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('tab', { name: 'Overview' }));
    state.search = '';
    view.rerender(<RunDetailPage />);

    expect(await screen.findByTestId('latest-analysis-summary')).toBeInTheDocument();
    expect(screen.queryByTestId('run-analysis-tab')).not.toBeInTheDocument();
  });

  it('summarizes the latest analysis on the overview and links to the tab', async () => {
    renderPage();

    const summary = await screen.findByTestId('latest-analysis-summary');
    expect(summary).toHaveTextContent('growth_rate');
    expect(summary).toHaveTextContent('completed');
    // A real href, so the entry point can be opened in a new tab like any other link.
    expect(screen.getByTestId('open-analysis-tab')).toHaveAttribute(
      'href',
      `/runs/${runId}?tab=analysis`
    );
  });

  it('reads one analysis run for the overview line, not a page of them', async () => {
    // Every listed run carries its whole nested results tree, and this line renders one row.
    renderPage();

    await screen.findByTestId('latest-analysis-summary');
    expect(state.listAnalysisRuns).toHaveBeenCalledWith({ run_id: runId, limit: 1 });
  });

  it('names a warning count on the overview line', async () => {
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [
        {
          ...analysisRun(),
          warnings: [{ code: 'missing_role', message: 'No product role.', detail: {} }],
        },
      ],
      total: 1,
      limit: 1,
      offset: 0,
      has_more: false,
    });
    renderPage();

    expect(await screen.findByTestId('latest-analysis-summary')).toHaveTextContent('1 warning');
  });

  it('does not report a failed history read as "no analysis"', async () => {
    state.listAnalysisRuns.mockRejectedValue(new APIError(500, 'Server Error'));
    renderPage();

    const summary = await screen.findByTestId('latest-analysis-summary');
    expect(summary).toHaveTextContent('Could not load');
    expect(summary).not.toHaveTextContent('No analysis yet');
  });

  it('says so when the run has no analysis yet', async () => {
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
    });
    renderPage();

    expect(await screen.findByText('No analysis yet')).toBeInTheDocument();
  });
});

// The corpus fields are what the runs table filters and sorts by; the Overview used to
// leave them in the raw metadata dump, unlabelled (#539).
describe('run detail overview corpus details', () => {
  const CORPUS_METADATA = {
    program: 'Upstream',
    site: 'Basel',
    scale_l: 250,
    organism: 'E. coli',
    product: 'mAb-1',
    campaign: 'C-7',
    source_file: 'batch-17.csv',
  };

  beforeEach(() => {
    vi.clearAllMocks();
    state.search = '';
    state.getEvents.mockResolvedValue({ run_id: runId, events: [], total: 0 });
    state.listAnalysisRuns.mockResolvedValue({
      analysis_runs: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
    });
    state.derivedMetrics.mockResolvedValue({
      run_id: runId,
      requested_quality_filter: ['good', 'suspect'],
      metrics: [],
      total: 0,
    });
  });

  /** The Details card's terms and values, as `Label: value` lines. */
  function detailEntries(): string[] {
    const terms = [...document.querySelectorAll('dt')];
    return terms.map((term) => `${term.textContent}: ${term.nextElementSibling?.textContent}`);
  }

  it('names each corpus field in the Details panel', async () => {
    state.get.mockResolvedValue({ ...run(), run_metadata: CORPUS_METADATA });
    renderPage();
    await screen.findByTestId('run-detail-title');

    expect(detailEntries()).toEqual(
      expect.arrayContaining([
        'Program: Upstream',
        'Site: Basel',
        'Scale (L): 250',
        'Organism: E. coli',
        'Product: mAb-1',
        'Campaign: C-7',
      ])
    );
  });

  it('leaves the rest of the metadata to the Metadata card, and repeats none of it', async () => {
    state.get.mockResolvedValue({ ...run(), run_metadata: CORPUS_METADATA });
    renderPage();
    await screen.findByTestId('run-detail-title');

    expect(screen.getByText('Metadata')).toBeInTheDocument();
    expect(screen.getByText('source_file')).toBeInTheDocument();
    expect(screen.getAllByText('Program')).toHaveLength(1);
    expect(screen.queryByText('scale_l')).toBeNull();
  });

  it('dashes a corpus field the run is missing', async () => {
    state.get.mockResolvedValue({
      ...run(),
      run_metadata: { program: 'Upstream', scale_l: 2 },
    });
    renderPage();
    await screen.findByTestId('run-detail-title');

    expect(detailEntries()).toEqual(expect.arrayContaining(['Program: Upstream', 'Site: --']));
    // Nothing else was in the metadata, so the raw card has nothing left to show.
    expect(screen.queryByText('Metadata')).toBeNull();
  });

  it('shows nothing at all for a run that carries no corpus fields', async () => {
    // A QA or hand-uploaded run: six dashes would be six rows of noise.
    state.get.mockResolvedValue({ ...run(), run_metadata: { source_file: 'qa.csv' } });
    renderPage();
    await screen.findByTestId('run-detail-title');

    expect(screen.queryByText('Program')).toBeNull();
    expect(screen.queryByText('Scale (L)')).toBeNull();
    expect(screen.getByText('source_file')).toBeInTheDocument();
  });

  it('ignores a metadata value that is not text or a number', async () => {
    state.get.mockResolvedValue({
      ...run(),
      run_metadata: { program: 'Upstream', site: '  ', scale_l: { nested: true } },
    });
    renderPage();
    await screen.findByTestId('run-detail-title');

    expect(detailEntries()).toEqual(
      expect.arrayContaining(['Site: --', 'Scale (L): --', 'Program: Upstream'])
    );
  });
});
