import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deferredReply, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import { toast } from '@/__tests__/toast-mock';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { Metric } from '@/lib/api/endpoints/metrics';
import { MetricsPage } from '../components/metrics-page';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));

function metric(code: string, displayName: string, isReviewed = true): Metric {
  return metricFixture(code, displayName, {
    id: '00000000-0000-4000-8000-000000000001',
    is_reviewed: isReviewed,
    measurement_category: 'process_variable',
  });
}

function listing(metrics: Metric[], total = metrics.length) {
  return {
    metrics: metrics.map((item) => ({ ...item, analysis_role: item.analysis_role ?? null })),
    total,
    limit: 50,
    offset: 0,
  };
}

let api: ReturnType<typeof stubApiFetch>;

const answerList = (...replies: Parameters<typeof inTurn<ReturnType<typeof listing>>>) =>
  api.on('get', '/api/metrics', inTurn(...replies));
const lastListQuery = () => Object.fromEntries(api.lastRequest('get', '/api/metrics').query);

const renderPage = (url = '/data-library/metrics', roles: string[] = []) =>
  renderApp(<MetricsPage />, { url, auth: { principal: { roles } } });

beforeEach(() => {
  api = stubApiFetch();
});

it('opens the requested metric from a link while the metrics page is already open', async () => {
  answerList(listing([metric('ph', 'pH')]));
  api.on(
    'get',
    '/api/metrics/{code}',
    metricFixture('methanol_conc', 'Methanol concentration', {
      quantity_kind: 'cumulative_amount_delivered',
      species: 'methanol',
    })
  );
  const { router } = await renderPage('/data-library/metrics');
  await userEvent.click(await screen.findByRole('tab', { name: 'Species' }));

  await act(() => router.navigate({ href: '/data-library/metrics?metric=methanol_conc' }));

  expect(await screen.findByRole('heading', { name: 'Methanol concentration' })).toBeVisible();
  expect(api.lastRequest('get', '/api/metrics/{code}').pathParams).toEqual({
    code: 'methanol_conc',
  });
  expect(screen.getByText('Quantity kind').nextElementSibling).toHaveTextContent(
    'Cumulative amount delivered'
  );
  expect(screen.getByText('Species', { selector: 'dt' }).nextElementSibling).toHaveTextContent(
    'methanol'
  );
});

it('keeps the Create metric dialog closed after a save succeeds during a list error', async () => {
  const user = userEvent.setup();
  const search = deferredReply<ReturnType<typeof listing>>();
  const save = deferredReply<Metric>();
  const titer = metric('titer', 'Titer');
  answerList(listing([metric('ph', 'pH')]), search.promise, listing([titer]));
  api.on('post', '/api/metrics', save.promise);
  await renderPage(undefined, ['admin']);

  await user.type(await screen.findByPlaceholderText('Search metrics...'), 'titer');
  await waitFor(() => expect(lastListQuery()).toMatchObject({ search: 'titer' }));
  await user.click(screen.getByRole('button', { name: 'New' }));
  const dialog = screen.getByRole('dialog', { name: 'Create metric' });
  await user.type(within(dialog).getByLabelText('Display name'), 'Titer');
  await user.click(within(dialog).getByRole('button', { name: 'Create metric' }));
  expect(await within(dialog).findByRole('button', { name: 'Saving...' })).toBeDisabled();

  search.resolve(refusal(500, 'Metric list unavailable'));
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

describe('metrics search', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('keeps the search box focused and typing while a new search loads', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    const pending = deferredReply<ReturnType<typeof listing>>();
    answerList(
      listing([metric('glucose', 'Glucose'), metric('ph', 'pH')]),
      pending.promise,
      listing([metric('glucose', 'Glucose')])
    );
    await renderPage();

    const input = await screen.findByPlaceholderText('Search metrics...');
    await user.type(input, 'gluc');
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });

    expect(lastListQuery()).toMatchObject({ search: 'gluc' });
    const searchBox = screen.getByPlaceholderText('Search metrics...');
    expect(searchBox).toBe(input);
    expect(searchBox).toHaveFocus();
    expect(searchBox).toHaveValue('gluc');
    expect(screen.getByRole('button', { name: /pH/ })).toBeInTheDocument();

    await user.type(searchBox, 'o');
    expect(searchBox).toHaveValue('gluco');

    await act(async () => {
      pending.resolve(listing([metric('glucose', 'Glucose')]));
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(lastListQuery()).toMatchObject({ search: 'gluco' });
    expect(screen.queryByRole('button', { name: /pH/ })).not.toBeInTheDocument();
    expect(screen.getByPlaceholderText('Search metrics...')).toHaveFocus();
  });
});
