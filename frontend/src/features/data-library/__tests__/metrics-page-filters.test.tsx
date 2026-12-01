import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { toast } from '@/__tests__/toast-mock';
import type { Metric } from '@/lib/validation/metrics.schema';
import { MetricsPage } from '../components/metrics-page';

const mocks = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), isAdmin: false }));

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: mocks.list, create: mocks.create } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'user:workspace-a',
    hasRole: (role: string) => role === 'admin' && mocks.isAdmin,
    isLoading: false,
  }),
}));
vi.mock('sonner', () => import('@/__tests__/toast-mock'));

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
  return Promise.withResolvers<T>();
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  return renderAt(
    '/',
    <QueryClientProvider client={client}>
      <MetricsPage />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  mocks.list.mockReset();
  mocks.create.mockReset();
  mocks.isAdmin = false;
});

it('keeps the Create metric dialog closed after a save succeeds during a list error', async () => {
  const user = userEvent.setup();
  const search = deferred<ReturnType<typeof listing>>();
  const save = deferred<Metric>();
  const titer = metric('titer', 'Titer');
  mocks.isAdmin = true;
  mocks.list
    .mockResolvedValueOnce(listing([metric('ph', 'pH')]))
    .mockReturnValueOnce(search.promise)
    .mockResolvedValueOnce(listing([titer]));
  mocks.create.mockReturnValueOnce(save.promise);
  await renderPage();

  await user.type(await screen.findByPlaceholderText('Search metrics...'), 'titer');
  await waitFor(() =>
    expect(mocks.list).toHaveBeenLastCalledWith(expect.objectContaining({ search: 'titer' }))
  );
  await user.click(screen.getByRole('button', { name: 'New' }));
  const dialog = screen.getByRole('dialog', { name: 'Create metric' });
  await user.type(within(dialog).getByLabelText('Display name'), 'Titer');
  await user.click(within(dialog).getByRole('button', { name: 'Create metric' }));
  expect(await within(dialog).findByRole('button', { name: 'Saving...' })).toBeDisabled();

  search.reject(new Error('Metric list unavailable'));
  expect(await screen.findByRole('heading', { name: 'Failed to load metrics' })).toBeVisible();
  expect(dialog).not.toBeInTheDocument();

  save.resolve(titer);
  await waitFor(() =>
    expect(toast.success).toHaveBeenCalledExactlyOnceWith('Metric created successfully')
  );
  expect(await screen.findByText('Titer')).toBeVisible();
  expect(screen.queryByRole('dialog', { name: 'Create metric' })).not.toBeInTheDocument();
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
    await renderPage();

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
    await renderPage();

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
    await renderPage();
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
