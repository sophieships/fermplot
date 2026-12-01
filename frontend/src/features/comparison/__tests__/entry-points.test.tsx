import { QueryClientProvider } from '@tanstack/react-query';
import { type RenderOptions, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { emptyRunFacets, runListItemFixture as runSummary } from '@/__tests__/fixtures/run';
import { createTestQueryClient } from '@/__tests__/query-client';
import { preloadRunsTable } from '@/__tests__/runs-table-preload';
import { ThemeProvider } from '@/components/theme-provider';
import RunsView from '@/features/runs/runs-view';
import { RunStatus } from '@/lib/run-status';

vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));

preloadRunsTable();

beforeEach(() => {
  navigation.pathname = '/runs';
});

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
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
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
        <ThemeProvider defaultTheme="light">{children}</ThemeProvider>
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
