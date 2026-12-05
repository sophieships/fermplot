import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { toast } from '@/__tests__/toast-mock';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { Metric, MetricsListParams } from '@/lib/api/endpoints/metrics';
import { MetricsPage } from '../components/metrics-page';

const mocks = vi.hoisted(() => ({ list: vi.fn(), get: vi.fn(), create: vi.fn(), isAdmin: false }));

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: { list: mocks.list, get: mocks.get, create: mocks.create },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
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
  return metricFixture(code, displayName, {
    id: '00000000-0000-4000-8000-000000000001',
    is_reviewed: isReviewed,
    measurement_category: 'process_variable',
  });
}

function listing(metrics: Metric[]) {
  return { metrics, total: metrics.length };
}

function deferred<T>() {
  return Promise.withResolvers<T>();
}

function renderPage(url = '/data-library/metrics') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  return renderAt(
    url,
    <QueryClientProvider client={client}>
      <MetricsPage />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  mocks.list.mockReset();
  mocks.get.mockReset();
  mocks.create.mockReset();
  mocks.isAdmin = false;
});

it('opens the requested metric from a link while the metrics page is already open', async () => {
  mocks.list.mockResolvedValue(listing([metric('ph', 'pH')]));
  mocks.get.mockResolvedValue(metric('methanol_conc', 'Methanol concentration'));
  const { router } = await renderPage('/data-library/metrics');
  await userEvent.click(await screen.findByRole('tab', { name: 'Species' }));

  await act(() => router.navigate({ href: '/data-library/metrics?metric=methanol_conc' }));

  expect(await screen.findByRole('heading', { name: 'Methanol concentration' })).toBeVisible();
  expect(mocks.get).toHaveBeenCalledWith('methanol_conc');
});

it('keeps a metric visible under Uncategorized for a new measurement category', async () => {
  mocks.list.mockResolvedValue(
    listing([
      metricFixture('titer', 'Titer', {
        measurement_category: 'concentration_sensor' as Metric['measurement_category'],
      }),
    ])
  );
  await renderPage();

  expect(await screen.findByText('Titer')).toBeInTheDocument();
  expect(screen.getByText('Uncategorized')).toBeInTheDocument();
});

it('shows neutral labels for unfamiliar classifications in metric detail', async () => {
  mocks.list.mockResolvedValue(listing([metric('titer', 'Titer')]));
  mocks.get.mockResolvedValue(
    metricFixture('titer', 'Titer', {
      measurement_category: 'sensor' as Metric['measurement_category'],
      quantity_kind: 'concentration_rate' as Metric['quantity_kind'],
    })
  );
  await renderPage();

  await userEvent.click(await screen.findByRole('button', { name: /Titer/ }));

  expect(await screen.findByText('Unknown category')).toBeInTheDocument();
  expect(screen.getByText('Unknown quantity kind')).toBeInTheDocument();
});

it('shows why the metric list failed and loads it again on retry', async () => {
  mocks.list
    .mockRejectedValueOnce(new Error('Metric list unavailable'))
    .mockResolvedValueOnce(listing([metric('ph', 'pH')]));
  await renderPage();

  expect(await screen.findByText('Metric list unavailable')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('button', { name: /pH/ })).toBeVisible();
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
  expect(await screen.findByText('Metric list unavailable')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Retry' })).toBeVisible();
  expect(dialog).not.toBeInTheDocument();

  save.resolve(titer);
  await waitFor(() =>
    expect(toast.success).toHaveBeenCalledExactlyOnceWith('Metric created successfully')
  );
  expect(await screen.findByText('Titer')).toBeVisible();
  expect(screen.queryByRole('dialog', { name: 'Create metric' })).not.toBeInTheDocument();
});

it('pages to the metrics past the first fifty', async () => {
  const user = userEvent.setup();
  const all = Array.from({ length: 51 }, (_, index) => {
    const number = String(index).padStart(2, '0');
    return metric(`metric_${number}`, `Metric ${number}`);
  });
  mocks.list.mockImplementation(({ offset = 0, limit = 50 }: MetricsListParams = {}) =>
    Promise.resolve({ metrics: all.slice(offset, offset + limit), total: all.length })
  );
  await renderPage();

  expect(await screen.findByRole('button', { name: /Metric 49/ })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Metric 50/ })).not.toBeInTheDocument();
  expect(screen.getByText('Page 1 of 2')).toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: 'Next' }));

  expect(await screen.findByRole('button', { name: /Metric 50/ })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Metric 00/ })).not.toBeInTheDocument();
  expect(mocks.list).toHaveBeenLastCalledWith(expect.objectContaining({ limit: 50, offset: 50 }));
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
