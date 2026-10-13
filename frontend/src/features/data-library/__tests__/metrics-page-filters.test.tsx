import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Metric } from '@/lib/validation/metrics.schema';
import { MetricsPage } from '../components/metrics-page';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const mocks = vi.hoisted(() => ({ list: vi.fn(), isAdmin: false }));

vi.mock('@/lib/api/endpoints/metrics', () => ({ metricsAPI: { list: mocks.list } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'user:workspace-a',
    hasRole: (role: string) => role === 'admin' && mocks.isAdmin,
    isLoading: false,
  }),
}));
vi.mock('../hooks/use-metric-mutations', () => ({
  useMetricMutations: () => ({
    delete: { mutate: vi.fn() },
    review: { mutate: vi.fn(), isPending: false },
  }),
}));
vi.mock('../components/metric-form', () => ({ MetricForm: () => null }));

function metric(code: string, displayName: string, isReviewed = true): Metric {
  return {
    id: '00000000-0000-4000-8000-000000000001',
    code,
    display_name: displayName,
    is_active: true,
    is_reviewed: isReviewed,
    measurement_category: 'process_variable',
    description: null,
    is_timeseries: true,
    molar_mass: null,
    alternative_names: [],
    sub_metrics: [],
    created_at: '2026-10-01T00:00:00Z',
    updated_at: '2026-10-01T00:00:00Z',
  };
}

function listing(metrics: Metric[]) {
  return { metrics, total: metrics.length };
}

function deferred<T>() {
  let resolve: (value: T) => void = () => {};
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  return render(
    <QueryClientProvider client={client}>
      <MetricsPage />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  mocks.list.mockReset();
  mocks.isAdmin = false;
});

describe('metrics search', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('keeps the search box focused and typing while a new search loads', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const pending = deferred<ReturnType<typeof listing>>();
    mocks.list
      .mockResolvedValueOnce(listing([metric('glucose', 'Glucose'), metric('ph', 'pH')]))
      .mockReturnValueOnce(pending.promise);
    renderPage();

    const input = await screen.findByPlaceholderText('Search metrics...');
    await user.type(input, 'gluc');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });

    expect(mocks.list).toHaveBeenLastCalledWith(expect.objectContaining({ search: 'gluc' }));
    const searchBox = screen.getByPlaceholderText('Search metrics...');
    expect(searchBox).toBe(input);
    expect(searchBox).toHaveFocus();
    expect(searchBox).toHaveValue('gluc');
    expect(screen.getByRole('button', { name: /pH/ })).toBeInTheDocument();

    await user.type(searchBox, 'o');
    expect(searchBox).toHaveValue('gluco');

    mocks.list.mockResolvedValueOnce(listing([metric('glucose', 'Glucose')]));
    await act(async () => {
      pending.resolve(listing([metric('glucose', 'Glucose')]));
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(mocks.list).toHaveBeenLastCalledWith(expect.objectContaining({ search: 'gluco' }));
    expect(screen.queryByRole('button', { name: /pH/ })).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText('Search metrics...')).toHaveFocus();
  });

  it('keeps the search box when a search matches nothing', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    mocks.list
      .mockResolvedValueOnce(listing([metric('ph', 'pH')]))
      .mockResolvedValueOnce(listing([]));
    renderPage();

    const input = await screen.findByPlaceholderText('Search metrics...');
    await user.type(input, 'zzz');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });

    expect(await screen.findByText('No metrics match "zzz"')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('Search metrics...')).toHaveValue('zzz');
  });
});

describe('metrics admin filters', () => {
  it('keeps the filters when they leave no metrics', async () => {
    mocks.isAdmin = true;
    mocks.list
      .mockResolvedValueOnce(listing([metric('ph', 'pH', false)]))
      .mockResolvedValueOnce(listing([]));
    renderPage();
    await screen.findByRole('button', { name: /pH/ });

    await userEvent.click(screen.getByRole('checkbox', { name: 'Include unreviewed' }));

    expect(await screen.findByText('No metrics match these filters')).toBeInTheDocument();
    expect(mocks.list).toHaveBeenLastCalledWith(
      expect.objectContaining({ include_unreviewed: false })
    );
    const checkbox = screen.getByRole('checkbox', { name: 'Include unreviewed' });
    expect(checkbox).not.toBeChecked();

    mocks.list.mockResolvedValueOnce(listing([metric('ph', 'pH', false)]));
    await userEvent.click(checkbox);

    expect(await screen.findByRole('button', { name: /pH/ })).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Include unreviewed' })).toBeChecked();
  });
});
