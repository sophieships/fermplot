import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderOptions, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ThemeProvider } from 'next-themes';
import type { ReactElement, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { RequestConfig } from '@/lib/api/types';

const mockPush = vi.fn();
const mockReplace = vi.fn();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: mockReplace }),
  usePathname: () => '/runs',
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ id: 'run-42' }),
}));

// Hoisted so the `vi.mock` factory below, which runs before this module's body, can see it.
const mockRunsGet = vi.hoisted(() => vi.fn());

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    list: vi.fn(),
    facets: vi.fn(),
    get: mockRunsGet,
    // The run-detail hook reads conditionally; delegate to the `get` stub these tests drive.
    getConditional: vi.fn(async (id: string, _etag?: string, config?: RequestConfig) => ({
      notModified: false as const,
      data: await mockRunsGet(id, config),
      etag: undefined,
    })),
    getData: vi.fn(),
    getEvents: vi.fn(),
  },
}));

vi.mock('@/lib/api/endpoints/curation', () => ({
  curationAPI: {
    listRunActions: vi
      .fn()
      .mockResolvedValue({ run_id: 'run-42', total: 0, actions: [], has_more: false }),
    markInvalid: vi.fn(),
    markSuspect: vi.fn(),
    restoreQuality: vi.fn(),
    addDeviationNote: vi.fn(),
    editValue: vi.fn(),
    reverseAction: vi.fn(),
  },
}));

vi.mock('@/lib/api/endpoints/metric-mappings', () => ({
  metricMappingsAPI: {
    listForRun: vi.fn().mockResolvedValue({
      mappings: [],
      total: 0,
      limit: 200,
      offset: 0,
      has_more: false,
    }),
    confirm: vi.fn(),
  },
}));

vi.mock('@/components/charts/run-time-series-chart', () => ({
  RunTimeSeriesChart: () => <div>chart</div>,
}));

// Run detail's overview summarizes the run's newest analysis; these entry-point assertions
// are about the Compare button and the tab strip around it.
vi.mock('@/lib/api/endpoints/analysis', () => ({
  analysisAPI: {
    list: vi.fn().mockResolvedValue({
      analysis_runs: [],
      total: 0,
      limit: 20,
      offset: 0,
      has_more: false,
    }),
    derivedMetrics: vi.fn(),
    create: vi.fn(),
    recompute: vi.fn(),
  },
}));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

import { SelectionToolbar } from '@/features/runs/components/selection-toolbar';
import { RunStatus } from '@/features/runs/types';
import { runsAPI } from '@/lib/api/endpoints/runs';
import type { RunSummary } from '@/lib/validation/runs.schema';

function renderWithProviders(ui: ReactElement, options?: Omit<RenderOptions, 'wrapper'>) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>
        <ThemeProvider attribute="class" defaultTheme="light">
          {children}
        </ThemeProvider>
      </QueryClientProvider>
    );
  }
  return render(ui, { wrapper: Wrapper, ...options });
}

describe('SelectionToolbar — Compare entry point', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.facets).mockResolvedValue({ facets: {}, total: 2 } as never);
  });

  it('renders Compare button when onCompare is provided', () => {
    renderWithProviders(
      <SelectionToolbar
        selectedCount={2}
        onClearSelection={vi.fn()}
        onExport={vi.fn()}
        onCompare={vi.fn()}
      />
    );
    expect(screen.getByTestId('compare-runs-button')).toBeInTheDocument();
  });

  // Compare is the selection bar's reason to exist, so it is always there — what changes
  // is whether the cohort cap lets it be pressed.
  it('disables Compare past the cohort cap', () => {
    renderWithProviders(
      <SelectionToolbar
        selectedCount={13}
        onClearSelection={vi.fn()}
        onExport={vi.fn()}
        onCompare={vi.fn()}
      />
    );
    expect(screen.getByTestId('compare-runs-button')).toBeDisabled();
  });

  it('calls onCompare when Compare button is clicked', async () => {
    const onCompare = vi.fn();
    renderWithProviders(
      <SelectionToolbar
        selectedCount={2}
        onClearSelection={vi.fn()}
        onExport={vi.fn()}
        onCompare={onCompare}
      />
    );
    await userEvent.click(screen.getByTestId('compare-runs-button'));
    expect(onCompare).toHaveBeenCalledTimes(1);
  });

  it('renders nothing visible when selectedCount is 0', () => {
    renderWithProviders(
      <SelectionToolbar
        selectedCount={0}
        onClearSelection={vi.fn()}
        onExport={vi.fn()}
        onCompare={vi.fn()}
      />
    );
    expect(screen.queryByTestId('compare-runs-button')).not.toBeInTheDocument();
    expect(screen.queryByText(/selected/)).not.toBeInTheDocument();
  });
});

function runSummary(overrides: Partial<RunSummary> = {}): RunSummary {
  return {
    id: 'run-1',
    name: 'Run A',
    status: RunStatus.COMPLETED,
    data_revision: '0',
    created_at: '2026-01-01T00:00:00Z',
    program: null,
    site: null,
    scale_l: null,
    organism: null,
    product: null,
    model_key: null,
    operation_mode: null,
    anomaly_profile: null,
    campaign: null,
    seed: null,
    tags: null,
    ...overrides,
  };
}

describe('RunsView — Compare navigation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: [
        runSummary({ id: 'run-1', name: 'Run A' }),
        runSummary({ id: 'run-2', name: 'Run B', status: RunStatus.RUNNING }),
      ],
      total: 2,
      limit: 50,
      offset: 0,
    });
  });

  // The compare-navigation path itself is untested here — see #452; the runs table's own
  // suites drive selection against the real DOM. What this covers is that RunsView mounts
  // and resolves its list without throwing.
  it('renders the runs list once loading resolves', async () => {
    // Import RunsView dynamically to ensure navigation mock is in place
    const { default: RunsView } = await import('@/features/runs/runs-view');
    renderWithProviders(<RunsView />);

    await waitFor(() => expect(screen.queryByTestId('runs-skeleton')).not.toBeInTheDocument());
  });
});

describe('Run detail Compare button', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.get).mockResolvedValue({
      id: 'run-42',
      name: 'Test Run',
      status: RunStatus.COMPLETED,
      data_revision: '0',
      timezone: 'UTC',
      run_start_ts_utc: null,
      run_end_ts_utc: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      experiment_id: null,
      description: null,
      run_metadata: {},
    });
  });

  it('renders Compare button in run detail header', async () => {
    const RunDetailPage = (await import('@/app/(dashboard)/runs/[id]/page')).default;
    renderWithProviders(<RunDetailPage />);

    await waitFor(() => {
      expect(screen.getByTestId('compare-run-button')).toBeInTheDocument();
    });
  });

  it('contains the run detail tabs in a mobile-safe scroll region', async () => {
    const longRunName =
      'uploadedfermentationrunwithaverylongunbrokenfilenamethatmustwraponnarrowscreens';
    const longExperimentId = 'experimentwithaverylongunbrokenidentifierthatmustnotwidenthepage';
    const longMetadataKey = 'sourcefilewithaverylongunbrokenmetadatakeythatmustwraponnarrowscreens';
    vi.mocked(runsAPI.get).mockResolvedValue({
      id: 'run-42',
      name: longRunName,
      status: RunStatus.COMPLETED,
      data_revision: '0',
      timezone: 'UTC',
      run_start_ts_utc: null,
      run_end_ts_utc: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      experiment_id: longExperimentId,
      description: null,
      run_metadata: {
        [longMetadataKey]: 'syntheticfermentationdataexportwithanextralongnameandnonaturalbreakcsv',
      },
    });
    const RunDetailPage = (await import('@/app/(dashboard)/runs/[id]/page')).default;
    renderWithProviders(<RunDetailPage />);

    const page = await screen.findByTestId('run-detail-page');
    expect(page).not.toHaveClass('overflow-x-hidden');
    expect(screen.getByTestId('run-detail-title')).toHaveClass(
      'min-w-0',
      'max-w-full',
      '[overflow-wrap:anywhere]'
    );
    // The page draws no breadcrumb of its own any more -- the app header owns the single
    // trail, and a long run name truncates there rather than wrapping.
    expect(screen.queryByTestId('run-detail-breadcrumb-page')).not.toBeInTheDocument();
    expect(document.querySelectorAll('[data-slot="breadcrumb"]')).toHaveLength(0);
    expect(screen.getByTestId('run-detail-experiment-summary')).toHaveClass(
      'min-w-0',
      'max-w-full',
      '[overflow-wrap:anywhere]'
    );
    expect(screen.getByText(longMetadataKey)).toHaveClass(
      'min-w-0',
      'max-w-full',
      '[overflow-wrap:anywhere]'
    );
    const tabsScroll = await screen.findByTestId('run-detail-tabs-scroll');
    expect(tabsScroll).toHaveClass('overflow-x-auto');
    expect(tabsScroll.querySelector('[data-slot="tabs-list"]')).toHaveClass('w-max');
    for (const trigger of tabsScroll.querySelectorAll('[data-slot="tabs-trigger"]')) {
      expect(trigger).toHaveClass('flex-none');
    }
  });

  it('navigates to comparison page with run ID when Compare is clicked', async () => {
    const RunDetailPage = (await import('@/app/(dashboard)/runs/[id]/page')).default;
    renderWithProviders(<RunDetailPage />);

    await waitFor(() => screen.getByTestId('compare-run-button'));
    await userEvent.click(screen.getByTestId('compare-run-button'));

    expect(mockPush).toHaveBeenCalledWith('/analytics/compare?runs=run-42');
  });
});
