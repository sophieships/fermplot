import { QueryClientProvider } from '@tanstack/react-query';
import { type RenderOptions, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ThemeProvider } from 'next-themes';
import type { ReactElement, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { emptyRunFacets, runListItemFixture as runSummary } from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import { preloadRunsTable } from '@/__tests__/runs-table-preload';
import RunDetailPage from '@/app/(dashboard)/runs/[id]/page';
import RunsView from '@/features/runs/runs-view';
import { RunStatus } from '@/lib/run-status';

vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));

preloadRunsTable();

beforeEach(() => {
  navigation.pathname = '/runs';
  navigation.params = { id: 'run-42' };
});

// Hoisted so the `vi.mock` factory below, which runs before this module's body, can see it.
const mockRunsGet = vi.hoisted(() => vi.fn<typeof runsAPI.get>());

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        list: vi.fn(),
        facets: vi.fn(),
        summary: vi
          .fn<typeof runsAPI.summary>()
          .mockResolvedValue({ sparkline_metric: null, columns: [], runs: [] }),
        get: mockRunsGet,
        getConditional: vi.fn<typeof runsAPI.getConditional>(async (id, _etag, config) => ({
          notModified: false,
          data: await mockRunsGet(id, config),
          etag: null,
        })),
        getData: vi.fn(),
        getEvents: vi.fn<typeof runsAPI.getEvents>(async (runId) => ({
          run_id: runId,
          events: [],
          total: 0,
        })),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);

vi.mock(
  '@/lib/api/endpoints/curation',
  () =>
    ({
      curationAPI: {
        listRunActions: vi
          .fn()
          .mockResolvedValue({ run_id: 'run-42', total: 0, limit: 50, offset: 0, actions: [] }),
        markInvalid: vi.fn(),
        markSuspect: vi.fn(),
        restoreQuality: vi.fn(),
        addDeviationNote: vi.fn(),
        editValue: vi.fn(),
        reverseAction: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/curation')>
);

vi.mock(
  '@/lib/api/endpoints/metric-mappings',
  () =>
    ({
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
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metric-mappings')>
);

vi.mock('@/components/charts/run-time-series-chart', () => ({
  RunTimeSeriesChart: () => <div>chart</div>,
}));

vi.mock(
  '@/lib/api/endpoints/analysis',
  () =>
    ({
      analysisAPI: {
        list: vi.fn().mockResolvedValue({
          analysis_runs: [],
          total: 0,
          limit: 20,
          offset: 0,
          has_more: false,
        }),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis')>
);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { navigation } from '@/__tests__/navigation-mock';
import { SelectionToolbar } from '@/features/runs/components/selection-toolbar';
import { runsAPI } from '@/lib/api/endpoints/runs';

function renderWithProviders(ui: ReactElement, options?: Omit<RenderOptions, 'wrapper'>) {
  const client = createTestQueryClient();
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
    vi.mocked(runsAPI.facets).mockResolvedValue({ facets: emptyRunFacets, total: 2 });
  });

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

describe('RunsView — Compare navigation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.facets).mockResolvedValue({ facets: emptyRunFacets, total: 2 });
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

  it('opens a comparison containing the runs selected from the loaded list', async () => {
    const user = userEvent.setup();
    renderWithProviders(<RunsView />);

    await user.click(await screen.findByRole('checkbox', { name: 'Select Run A' }));
    await user.click(screen.getByRole('checkbox', { name: 'Select Run B' }));
    await user.click(screen.getByTestId('compare-runs-button'));

    expect(navigation.push).toHaveBeenCalledOnce();
    const destination = new URL(
      navigation.push.mock.lastCall?.[0] as string,
      'https://fermplot.test'
    );
    expect(destination.pathname).toBe('/analytics/compare');
    expect(destination.searchParams.get('runs')).toBe('run-1,run-2');
  });
});

describe('Run detail Compare button', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.get).mockResolvedValue({
      server_release: null,
      duration_hours: null,
      organism: null,
      strain: null,
      id: 'run-42',
      name: 'Test Run',
      status: RunStatus.COMPLETED,
      has_curated_generation: true,
      catalog_fingerprint: 'a'.repeat(64),
      data_revision: '0',
      timezone: 'UTC',
      origin_ts_utc: null,
      origin_kind: null,
      run_start_ts_utc: null,
      run_end_ts_utc: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      experiment_id: null,
      description: null,
      metadata: {},
    });
  });

  it('contains the run detail tabs in a mobile-safe scroll region', async () => {
    const longRunName =
      'uploadedfermentationrunwithaverylongunbrokenfilenamethatmustwraponnarrowscreens';
    const longExperimentId = 'experimentwithaverylongunbrokenidentifierthatmustnotwidenthepage';
    const longMetadataKey = 'sourcefilewithaverylongunbrokenmetadatakeythatmustwraponnarrowscreens';
    vi.mocked(runsAPI.get).mockResolvedValue({
      server_release: null,
      duration_hours: null,
      organism: null,
      strain: null,
      id: 'run-42',
      name: longRunName,
      status: RunStatus.COMPLETED,
      has_curated_generation: true,
      catalog_fingerprint: 'a'.repeat(64),
      data_revision: '0',
      timezone: 'UTC',
      origin_ts_utc: null,
      origin_kind: null,
      run_start_ts_utc: null,
      run_end_ts_utc: null,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
      experiment_id: longExperimentId,
      description: null,
      metadata: {
        [longMetadataKey]: 'syntheticfermentationdataexportwithanextralongnameandnonaturalbreakcsv',
      },
    });
    navigation.search = 'tab=overview';
    renderWithProviders(<RunDetailPage />);

    const page = await screen.findByTestId('run-detail-page');
    expect(page).not.toHaveClass('overflow-x-hidden');
    expect(screen.getByTestId('run-detail-title')).toHaveClass(
      'min-w-0',
      'max-w-full',
      '[overflow-wrap:anywhere]'
    );
    expect(screen.queryByTestId('run-detail-breadcrumb-page')).not.toBeInTheDocument();
    expect(document.querySelectorAll('[data-slot="breadcrumb"]')).toHaveLength(0);
    expect(screen.getByTestId('run-detail-experiment-summary')).toHaveClass(
      'min-w-0',
      'max-w-full',
      '[overflow-wrap:anywhere]'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Provenance' }));
    expect(screen.getByText(new RegExp(`^${longMetadataKey}$`, 'i'))).toHaveClass(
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
    renderWithProviders(<RunDetailPage />);

    await waitFor(() => screen.getByTestId('compare-run-button'));
    await userEvent.click(screen.getByTestId('compare-run-button'));

    expect(navigation.push).toHaveBeenCalledWith('/analytics/compare?runs=run-42');
  });
});
