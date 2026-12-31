import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { type ApiFetchStub, deferredBody, inTurn, refusal } from '@/__tests__/fetch-stub';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import type { AppRouter } from '@/__tests__/memory-router';
import {
  forRun,
  oneEvent,
  RUN,
  RUN_EVENTS,
  renderPage,
  serveRunPage,
} from '@/features/runs/__tests__/run-detail-page';
import type { RunDetail, RunEventsResponse } from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';
import { RunStatus } from '@/lib/run-status';

const RUN_DATA = '/api/runs/{run_id}/data';
const FLAGGED_POINTS = '/api/runs/{run_id}/flagged-points';
const auth = { role: 'scientist' };
const runUrl = '/runs/run-1';
const runA = runDetailFixture({ id: 'run-a', name: 'Run A' });
const runB = runDetailFixture({ id: 'run-b', name: 'Run B' });
const emptyRun = runDetailFixture({ status: RunStatus.DRAFT, has_curated_generation: false });

const runsRead = (
  api: ApiFetchStub,
  path: typeof RUN | typeof RUN_EVENTS | typeof RUN_DATA | typeof FLAGGED_POINTS
) => [...new Set(api.requestsTo('get', path).map(({ pathParams }) => pathParams.run_id))];

function openRunB(router: AppRouter) {
  return act(() =>
    router.navigate({ to: '/runs/$id', params: { id: 'run-b' }, search: (current) => current })
  );
}

describe('run detail tab addressing', () => {
  it('opens the tab named in the URL', async () => {
    const api = serveRunPage();
    await renderPage(`${runUrl}?tab=analysis`, { auth });

    expect(await screen.findByTestId('run-analysis-tab')).toBeInTheDocument();
    await waitFor(() => {
      const { pathParams } = api.lastRequest('get', '/api/runs/{run_id}/quantities');
      expect(pathParams).toEqual({ run_id: 'run-1' });
      expect(screen.getByRole('button', { name: 'Add growth rate' })).toBeVisible();
    });
  });

  it.each([
    ['no tab', runUrl],
    ['a tab it does not know', `${runUrl}?tab=not-a-tab`],
  ])('opens a run with data on its charts when the URL names %s', async (_case, url) => {
    serveRunPage();
    await renderPage(url, { auth });

    expect(await screen.findByTestId('data-tab-skeleton')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Data' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByTestId('latest-analysis-summary')).not.toBeInTheDocument();
    expect(screen.queryByTestId('run-analysis-tab')).not.toBeInTheDocument();
  });

  it('opens the overview when the URL names it on a run with data', async () => {
    serveRunPage();
    await renderPage(`${runUrl}?tab=overview`, { auth });

    expect(await screen.findByTestId('latest-analysis-summary')).toBeInTheDocument();
    expect(screen.queryByTestId('data-tab-skeleton')).not.toBeInTheDocument();
  });

  it.each([
    [
      'names the overview in the URL when it is chosen on a run that opens on Data',
      runUrl,
      'Overview',
      `${runUrl}?tab=overview`,
    ],
    [
      'drops the tab parameter when the landing tab is selected',
      `${runUrl}?tab=analysis`,
      'Data',
      runUrl,
    ],
    [
      'keeps query parameters it does not own',
      `${runUrl}?foo=bar`,
      'Analysis',
      `${runUrl}?foo=bar&tab=analysis`,
    ],
  ])('%s', async (_case, url, tab, written) => {
    serveRunPage();
    const { router } = await renderPage(url, { auth });

    await userEvent.click(await screen.findByRole('tab', { name: tab }));

    await waitFor(() => expect(router.state.location.href).toBe(written));
    expect(router.history.length).toBe(1);
  });

  it('opens a run without data on the overview and follows the URL to another tab', async () => {
    serveRunPage(emptyRun);
    const { router } = await renderPage(runUrl, { auth });
    expect(await screen.findByTestId('latest-analysis-summary')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute('aria-selected', 'true');

    await act(() => router.navigate({ href: `${runUrl}?tab=analysis` }));

    expect(await screen.findByTestId('run-analysis-tab')).toBeInTheDocument();
    expect(screen.queryByTestId('latest-analysis-summary')).not.toBeInTheDocument();

    await act(() => router.navigate({ href: runUrl }));

    expect(await screen.findByTestId('latest-analysis-summary')).toBeInTheDocument();
    expect(screen.queryByTestId('run-analysis-tab')).not.toBeInTheDocument();
  });

  it('reads the events once for the tab count and the Events tab', async () => {
    const api = serveRunPage();
    api.on('get', RUN_EVENTS, oneEvent('Feed started'));
    await renderPage(`${runUrl}?tab=events`, { auth });

    expect(await screen.findByRole('cell', { name: 'Feed started' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Events 1' })).toBeInTheDocument();
    expect(api.requestsTo('get', RUN_EVENTS)).toHaveLength(1);
  });

  it('opens a comparison of this run from its Compare button', async () => {
    serveRunPage();
    const { router } = await renderPage(runUrl, { auth });

    await userEvent.click(await screen.findByTestId('compare-run-button'));

    await waitFor(() => expect(router.state.location.href).toBe('/analytics/compare?runs=run-1'));
  });
});

describe('run detail loading', () => {
  it('keeps the run readable and warns when chart events cannot be loaded', async () => {
    const api = serveRunPage(runA);
    api.on('get', RUN_EVENTS, refusal(500, 'Events unavailable'));

    await renderPage('/runs/run-a');

    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A');
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Events unavailable');
    expect(screen.getByRole('tab', { name: /^Events$/ })).toBeInTheDocument();
    api.on('get', RUN_EVENTS, oneEvent('Feed started'));

    await userEvent.click(within(alert).getByRole('button', { name: 'Retry' }));

    expect(await screen.findByRole('tab', { name: 'Events 1' })).toBeInTheDocument();
    expect(screen.queryByText('Events unavailable')).not.toBeInTheDocument();
  });

  it('fails the whole dataset when its charts cannot be read, and reads again on retry', async () => {
    const api = serveRunPage();
    api.on('get', RUN_DATA, refusal(500, 'Scientific dataset unavailable'));
    await renderPage(runUrl);

    expect(await screen.findByRole('alert')).toHaveTextContent('Scientific dataset unavailable');
    expect(screen.queryByTestId('metric-panel')).not.toBeInTheDocument();
    const before = api.requestsTo('get', RUN_DATA).length;

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    await waitFor(() => expect(api.requestsTo('get', RUN_DATA).length).toBeGreaterThan(before));
    expect(runsRead(api, RUN_DATA)).toEqual(['run-1']);
  });

  it('aborts and ignores a prior run response after navigation', async () => {
    const first = deferredBody<RunDetail>();
    const api = serveRunPage();
    api.on('get', RUN, forRun<Response | RunDetail>({ 'run-a': first.response, 'run-b': runB }));

    const view = await renderPage('/runs/run-a');
    await waitFor(() => expect(api.requestsTo('get', RUN)).toHaveLength(1));
    await openRunB(view.router);

    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run B');
    expect(api.requestsTo('get', RUN)[0].signal?.aborted).toBe(true);
    await act(async () => first.resolve(runA));
    expect(screen.getByTestId('run-detail-title')).toHaveTextContent('Run B');
    expect(runsRead(api, RUN)).toEqual(['run-a', 'run-b']);
  });

  it('aborts and ignores prior event responses after navigation', async () => {
    const first = deferredBody<RunEventsResponse>();
    const api = serveRunPage();
    api.on('get', RUN, forRun({ 'run-a': runA, 'run-b': runB }));
    api.on(
      'get',
      RUN_EVENTS,
      forRun<Response | RunEventsResponse>({
        'run-a': first.response,
        'run-b': oneEvent('sample', 'Run B event'),
      })
    );

    const view = await renderPage('/runs/run-a?tab=events');
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A');
    await waitFor(() => expect(api.requestsTo('get', RUN_EVENTS)).toHaveLength(1));
    await openRunB(view.router);

    expect(await screen.findByText('Run B event')).toBeInTheDocument();
    expect(api.requestsTo('get', RUN_EVENTS)[0].signal?.aborted).toBe(true);
    await act(async () => first.resolve(oneEvent('sample', 'Run A event')));
    expect(screen.queryByText('Run A event')).not.toBeInTheDocument();
    expect(screen.getByText('Run B event')).toBeInTheDocument();
    expect(runsRead(api, RUN)).toEqual(['run-a', 'run-b']);
    expect(runsRead(api, RUN_EVENTS)).toEqual(['run-a', 'run-b']);
  });

  it('hides the prior run and its events while the next run loads', async () => {
    const api = serveRunPage();
    api.on(
      'get',
      RUN,
      forRun<RunDetail | Promise<never>>({ 'run-a': runA, 'run-b': new Promise(() => {}) })
    );
    api.on(
      'get',
      RUN_EVENTS,
      forRun<RunEventsResponse | Promise<never>>({
        'run-a': oneEvent('sample', 'Run A event'),
        'run-b': new Promise(() => {}),
      })
    );

    const view = await renderPage('/runs/run-a?tab=events');
    expect(await screen.findByTestId('run-detail-title')).toHaveTextContent('Run A');
    expect(await screen.findByText('Run A event')).toBeInTheDocument();

    await openRunB(view.router);

    expect(screen.queryByTestId('run-detail-title')).not.toBeInTheDocument();
    expect(screen.queryByText('Run A event')).not.toBeInTheDocument();
    await waitFor(() => expect(runsRead(api, RUN)).toEqual(['run-a', 'run-b']));
  });

  it.each([
    ['missing run', refusal(404, 'Not Found'), 'Run not found'],
    ['failed read', refusal(500, 'Run A failed'), 'Run A failed'],
  ])('reports a %s and hides the report while the next run loads', async (_case, reply, shown) => {
    const api = serveRunPage();
    api.on(
      'get',
      RUN,
      forRun<typeof reply | Promise<never>>({ 'run-a': reply, 'run-b': new Promise(() => {}) })
    );

    const view = await renderPage('/runs/run-a');
    expect(await screen.findByText(shown)).toBeInTheDocument();

    await openRunB(view.router);

    expect(screen.queryByText(shown)).not.toBeInTheDocument();
    await waitFor(() => expect(runsRead(api, RUN)).toEqual(['run-a', 'run-b']));
  });
});

it('lists automatic and manual flags and opens the selected reading in Data', async () => {
  const automatic: components['schemas']['FlaggedPointRead'] = {
    metric_code: 'ph',
    metric_name: 'pH',
    unit: null,
    data_source_id: '37681c73-419c-4814-aabb-4f3fa7d74cf3',
    column_name: 'Acidity',
    row_index: 1,
    time_hours: 17.5,
    value: 15,
    quality: 'suspect',
    validation_flags: [
      { rule: 'above_range', severity: 'warn', message: 'Above range', params: {} },
    ],
    curation: null,
  };
  const manual: typeof automatic = {
    ...automatic,
    row_index: 2,
    time_hours: 18.5,
    value: 12,
    quality: 'bad',
    validation_flags: [],
    curation: {
      id: '496ed861-84e1-49d8-9baf-2966559c6500',
      action_type: 'mark_invalid',
      reason: 'Probe disconnected',
    },
  };
  const api = serveRunPage();
  api.on(
    'get',
    FLAGGED_POINTS,
    inTurn(
      { total: 2, limit: 50, offset: 0, points: [automatic, manual] },
      { total: 1, limit: 50, offset: 0, points: [manual] }
    )
  );
  api.on('get', '/api/runs/{run_id}/curation-actions', {
    run_id: 'run-1',
    total: 0,
    limit: 50,
    offset: 0,
    actions: [],
  });

  await renderPage(`${runUrl}?tab=quality`);

  const table = await screen.findByRole('table', { name: 'Flagged points' });
  const ruleRow = within(within(table).getByRole('row', { name: /Above range/ }));
  expect(ruleRow.getByRole('cell', { name: '17.5 h' })).toBeInTheDocument();
  expect(ruleRow.getByRole('cell', { name: '15' })).toBeInTheDocument();
  expect(ruleRow.getByText('Suspect')).toBeInTheDocument();
  expect(ruleRow.getByRole('link', { name: 'pH' })).toHaveAttribute(
    'href',
    expect.stringContaining(`${runUrl}?tab=data&metrics=ph&point=17.5`)
  );
  expect(await screen.findByText('No curation actions recorded for this run.')).toBeInTheDocument();

  const actionRow = within(table).getByRole('row', { name: /Probe disconnected/ });
  await userEvent.click(within(actionRow).getByRole('link', { name: 'pH' }));

  expect(screen.getByRole('tab', { name: 'Data' })).toHaveAttribute('aria-selected', 'true');
  const selected = await screen.findByRole('table', { name: 'Flagged point' });
  expect(within(selected).getByRole('cell', { name: '18.5 h' })).toBeInTheDocument();
  expect(within(selected).getByRole('cell', { name: /Probe disconnected/ })).toBeInTheDocument();
  expect(Object.fromEntries(api.lastRequest('get', FLAGGED_POINTS).query)).toMatchObject({
    data_source_id: '37681c73-419c-4814-aabb-4f3fa7d74cf3',
    column_name: 'Acidity',
    row_index: '2',
  });
  await waitFor(() => {
    const { query } = api.lastRequest('get', RUN_DATA);
    expect(query.getAll('metrics')).toEqual(['ph']);
    expect(Object.fromEntries(query)).toMatchObject({
      start_hours: '18',
      end_hours: '19',
      quality: 'good,suspect,bad',
    });
  });
  expect(runsRead(api, RUN_DATA)).toEqual(['run-1']);
  expect(runsRead(api, FLAGGED_POINTS)).toEqual(['run-1']);
});
