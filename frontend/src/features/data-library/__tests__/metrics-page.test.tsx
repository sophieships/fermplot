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
  renderApp(<MetricsPage />, {
    url,
    auth: { principal: { roles: ['admin'], platform_roles: roles } },
  });

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', '/api/units', []);
});

const pigment = {
  ...metric('pigment', 'Pigment'),
  calculation: {
    status: 'pending',
    unit: 'mg/L',
    dimension: 'concentration',
    conversion: null,
    source_units: null,
    absent_unit: null,
    review_digest: 'a'.repeat(64),
  },
} satisfies Metric;

it('lets an administrator approve the displayed unit and choose how to treat missing units', async () => {
  const user = userEvent.setup();
  answerList(listing([pigment]));
  api.on('get', '/api/metrics/{code}', pigment);
  api.on('post', '/api/metrics/{code}/review', pigment);
  await renderPage('/data-library/metrics?metric=pigment', ['admin']);

  expect(await screen.findByText('Concentration')).toBeVisible();
  const missing = screen.getByRole('combobox', { name: 'Unit missing in file' });
  expect(missing).toHaveTextContent('Exclude readings without a unit');
  await user.click(missing);
  await user.click(screen.getByRole('option', { name: 'Use mg/L' }));
  await user.click(screen.getByRole('button', { name: 'Approve mg/L for all workspaces' }));
  await waitFor(() =>
    expect(api.lastRequest('post', '/api/metrics/{code}/review').body).toEqual({
      absent_unit: 'adopt_canonical',
      review_digest: pigment.calculation.review_digest,
    })
  );
});

it('shows exactly which file units a calculation approval covers', async () => {
  const approved = {
    ...pigment,
    calculation: {
      ...pigment.calculation,
      status: 'approved',
      source_units: ['g/L', 'mg/L', '% w/v'],
    },
  } satisfies Metric;
  answerList(listing([approved]));
  api.on('get', '/api/metrics/{code}', approved);
  await renderPage('/data-library/metrics?metric=pigment');
  expect(await screen.findByText('Approved file units')).toBeVisible();
  expect(screen.getByText('g/L, mg/L, % w/v')).toBeVisible();
});

it('tells other roles who can approve a calculation', async () => {
  answerList(listing([pigment]));
  api.on('get', '/api/metrics/{code}', pigment);
  await renderPage('/data-library/metrics?metric=pigment');
  expect(await screen.findByText(/Only an installation administrator/)).toBeVisible();
  expect(screen.queryByRole('button', { name: /Approve mg/ })).not.toBeInTheDocument();
});

it('opens the requested metric from a link while the metrics page is already open', async () => {
  answerList(listing([metric('ph', 'pH')]));
  api.on('get', '/api/metrics/{code}', metric('methanol_conc', 'Methanol concentration'));
  const { router } = await renderPage('/data-library/metrics');
  await userEvent.click(await screen.findByRole('tab', { name: 'Species' }));

  await act(() => router.navigate({ href: '/data-library/metrics?metric=methanol_conc' }));

  expect(await screen.findByRole('heading', { name: 'Methanol concentration' })).toBeVisible();
  expect(api.lastRequest('get', '/api/metrics/{code}').pathParams).toEqual({
    code: 'methanol_conc',
  });
});

it('keeps a metric visible under Uncategorized for a new measurement category', async () => {
  answerList(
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
  answerList(listing([metric('titer', 'Titer')]));
  api.on(
    'get',
    '/api/metrics/{code}',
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

it('shows what a metric measures, and why its detail failed until a retry reads it', async () => {
  answerList(listing([metric('glucose_delivered', 'Glucose delivered')]));
  api.on(
    'get',
    '/api/metrics/{code}',
    inTurn(
      refusal(500, 'Metric service unavailable'),
      metricFixture('glucose_delivered', 'Glucose delivered', {
        quantity_kind: 'cumulative_amount_delivered',
        species: 'glucose',
      })
    )
  );
  await renderPage('/data-library/metrics?metric=glucose_delivered');

  expect(await screen.findByText('Metric service unavailable')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect((await screen.findByText('Quantity kind')).nextElementSibling).toHaveTextContent(
    'Cumulative amount delivered'
  );
  expect(screen.getByText('Species', { selector: 'dt' }).nextElementSibling).toHaveTextContent(
    'glucose'
  );
});

it('shows why the metric list failed and loads it again on retry', async () => {
  answerList(refusal(500, 'Metric list unavailable'), listing([metric('ph', 'pH')]));
  await renderPage();

  expect(await screen.findByText('Metric list unavailable')).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('button', { name: /pH/ })).toBeVisible();
});

it('keeps the Create metric dialog closed after a save succeeds during a list error', async () => {
  const user = userEvent.setup();
  const search = deferredReply<ReturnType<typeof listing>>();
  const save = deferredReply<Metric>();
  const titer = metric('titer', 'Titer');
  answerList(listing([metric('ph', 'pH')]), search.promise, listing([titer]));
  api.on('post', '/api/metrics', save.promise);
  api.on('get', '/api/metrics/{code}', titer);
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
  expect(await screen.findByRole('heading', { name: 'Titer' })).toBeVisible();
  expect(screen.queryByRole('dialog', { name: 'Create metric' })).not.toBeInTheDocument();
});

it('pages to the metrics past the first fifty', async () => {
  const user = userEvent.setup();
  const all = Array.from({ length: 51 }, (_, index) => {
    const number = String(index).padStart(2, '0');
    return metric(`metric_${number}`, `Metric ${number}`);
  });
  api.on('get', '/api/metrics', ({ query }) => {
    const offset = Number(query.get('offset'));
    return listing(all.slice(offset, offset + Number(query.get('limit'))), all.length);
  });
  await renderPage();

  expect(await screen.findByRole('button', { name: /Metric 49/ })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Metric 50/ })).not.toBeInTheDocument();
  expect(screen.getByText('Page 1 of 2')).toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: 'Next' }));

  expect(await screen.findByRole('button', { name: /Metric 50/ })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Metric 00/ })).not.toBeInTheDocument();
  expect(lastListQuery()).toMatchObject({ limit: '50', offset: '50' });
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

  it('keeps the search box when a search matches nothing', async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
    answerList(listing([metric('ph', 'pH')]), listing([]));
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
    answerList(listing([metric('ph', 'pH', false)]), listing([]));
    await renderPage(undefined, ['admin']);
    await screen.findByRole('button', { name: /pH/ });

    await userEvent.click(screen.getByRole('checkbox', { name: 'Include unreviewed' }));

    expect(await screen.findByText('No metrics match these filters')).toBeInTheDocument();
    expect(lastListQuery()).toMatchObject({ include_unreviewed: 'false' });
    const checkbox = screen.getByRole('checkbox', { name: 'Include unreviewed' });
    expect(checkbox).not.toBeChecked();

    answerList(listing([metric('ph', 'pH', false)]));
    await userEvent.click(checkbox);

    expect(await screen.findByRole('button', { name: /pH/ })).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Include unreviewed' })).toBeChecked();
  });
});
