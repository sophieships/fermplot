import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { inTurn, refusal } from '@/__tests__/fetch-stub';
import { ReferenceRuns } from '../components/reference-runs';
import { charted, RUN_A, RUN_B, renderView, stubCompareApi } from './compare-view-fixtures';

vi.mock(
  'echarts-for-react/lib/core',
  async () => (await import('./compare-view-fixtures')).mockCompareChart
);

const saved = {
  id: 'starter',
  name: 'Starter runs',
  run_ids: [RUN_B, 'c', 'd'],
  archived: false,
  archived_run_ids: [],
  record_revision: '1',
  names: { [RUN_B]: 'Pilot B', c: 'Pilot C', d: 'Pilot D' },
};

it('shows the local range, marks actual departures and switches to individual runs', async () => {
  const api = stubCompareApi();
  const user = userEvent.setup();
  api.on('get', '/api/reference-sets', [saved]);
  api.on('get', '/api/reference-sets/{set_id}/runs/{run_id}', {
    names: { [RUN_A]: 'Current', [RUN_B]: 'Pilot B', c: 'Pilot C', d: 'Pilot D' },
    input_revisions: [RUN_A, RUN_B, 'c', 'd'].map((run_id) => ({ run_id, data_revision: '7' })),
    anchor: null,
    record_revision: '1',
    withheld: [
      {
        panel: {
          metric_id: RUN_B,
          metric_code: 'glucose',
          unit_symbol: 'g/L',
          metric_version: 1,
          unit_id: null,
          basis: null,
          method: null,
          frame: 'run_relative',
          source_kind: 'assay',
        },
        reason: 'no_matching_references',
        excluded: { [RUN_B]: 'other_unit', c: 'no_readings', d: 'multiple_series' },
      },
    ],
    bands: [
      {
        panel: {
          metric_id: RUN_A,
          metric_code: 'biomass',
          unit_symbol: 'g/L',
          metric_version: 1,
          unit_id: null,
          basis: null,
          method: null,
          frame: 'run_relative',
          source_kind: 'assay',
        },
        hours: [0, 1, 2],
        n: [3, 3, 1],
        target: [1, 6, 9],
        median: [2, 3, null],
        low: [2, 2, null],
        high: [3, 4, null],
        individual: { [RUN_B]: [null, null, 5] },
        stepped: false,
        observed: {
          [RUN_A]: [
            [0, 1],
            [1, 6],
            [2, 9],
          ],
          [RUN_B]: [
            [1, 2],
            [2, 5],
          ],
        },
        gaps: {},
        excluded: {},
        outside_count: 1,
        between_count: 1,
        between: [{ hours: 0, value: 1, difference: -1, n: 3, brackets: { c: [-1, 1] } }],
        differences: [{ hours: 1, value: 6, difference: 2, n: 3, brackets: {} }],
      },
    ],
  });
  await renderView(<ReferenceRuns runs={[{ id: RUN_A, name: 'Current' }]} />, undefined, 'viewer');
  await user.click(screen.getByRole('button', { name: 'Reference runs' }));
  await user.click(await screen.findByRole('combobox', { name: 'Reference set' }));
  await user.click(await screen.findByRole('option', { name: 'Starter runs' }));
  expect(
    await screen.findByRole('row', {
      name: /1 h.*Biomass.*2 g\/L above.*outside the range of these 3 runs/i,
    })
  ).toBeVisible();
  expect(screen.getByText(/Glucose.*No matching references/)).toBeVisible();
  expect(screen.getByText('Pilot B · Different unit')).toBeVisible();
  expect(screen.getByText('Pilot C · No usable readings')).toBeVisible();
  expect(screen.getByText('Pilot D · Multiple series · withheld')).toBeVisible();
  await waitFor(() =>
    expect(charted.options.at(-1)).toMatchObject({
      series: expect.arrayContaining([
        expect.objectContaining({
          type: 'scatter',
          name: 'Current',
          data: [
            [0, 1],
            [1, 6],
            [2, 9],
          ],
        }),
        expect.objectContaining({ type: 'scatter', symbol: 'diamond', data: [[1, 6]] }),
        expect.objectContaining({
          type: 'custom',
          data: [
            [0, 2, 3],
            [1, 2, 4],
            [2, null, null],
          ],
        }),
      ]),
    })
  );
  expect(screen.getByRole('region', { name: 'Between reference samples' })).toHaveTextContent(
    'Pilot C · -1 h – 1 h'
  );
  fireEvent.change(screen.getByRole('slider'), { target: { value: '2' } });
  expect(
    screen.getByText(/2 h · Current 9 · 1 reference run · Range needs 3 runs · Pilot B 5/)
  ).toBeVisible();
  expect(screen.getByRole('region', { name: 'Outside readings' })).toHaveAttribute('tabindex', '0');
  await user.click(screen.getByRole('button', { name: 'Refresh' }));
  await waitFor(() => expect(api.requestsTo('get', '/api/reference-sets')).toHaveLength(2));
  expect(screen.getByRole('slider')).toHaveValue('2');
  await user.click(screen.getByRole('combobox', { name: 'Alignment' }));
  await user.click(screen.getByRole('option', { name: 'Inoculation' }));
  await waitFor(() =>
    expect(
      api
        .lastRequest('get', '/api/reference-sets/{set_id}/runs/{run_id}')
        .query.get('event_anchor_kind')
    ).toBe('inoculation')
  );
});

it('saves a scientist selection and shows when its member has been archived', async () => {
  const api = stubCompareApi();
  const user = userEvent.setup();
  const archived = { ...saved, archived: true, archived_run_ids: [RUN_B], run_ids: [RUN_B] };
  api.on('get', '/api/reference-sets', () =>
    api.requestsTo('post', '/api/reference-sets').length ? [archived] : []
  );
  api.on('post', '/api/reference-sets', {
    receipt_id: RUN_A,
    operation: 'reference_set.create',
    idempotency_key: 'key',
    status_code: 201,
    committed_at: '2026-12-31T01:00:00Z',
    result: { kind: 'reference_set', id: saved.id, record_revision: '1' },
  });
  await renderView(<ReferenceRuns runs={[{ id: RUN_A, name: 'Today' }]} />, undefined, 'scientist');
  await user.click(screen.getByRole('button', { name: 'Reference runs' }));
  await user.type(await screen.findByLabelText('Set name'), 'Starter runs');
  await user.click(await screen.findByRole('checkbox', { name: 'run_b' }));
  await user.click(screen.getByRole('button', { name: /Save set/ }));
  expect(await screen.findByText(/A reference run was archived/)).toBeVisible();
  expect(api.lastRequest('post', '/api/reference-sets').body).toEqual({
    name: 'Starter runs',
    run_ids: [RUN_B],
  });
  await user.click(screen.getByRole('button', { name: 'Edit set' }));
  expect(screen.getByRole('button', { name: 'Remove Pilot B' })).toBeVisible();
});

it('keeps an unsaved selection through a failed reload, a new shared set and an outside click', async () => {
  const api = stubCompareApi();
  const user = userEvent.setup();
  api.on(
    'get',
    '/api/reference-sets',
    inTurn<(typeof saved)[]>([], refusal(503, 'Unavailable'), [saved])
  );
  await renderView(<ReferenceRuns runs={[{ id: RUN_A, name: 'Today' }]} />, undefined, 'scientist');
  await user.click(screen.getByRole('button', { name: 'Reference runs' }));
  await user.type(await screen.findByLabelText('Set name'), 'Weekly');
  await user.click(await screen.findByRole('checkbox', { name: 'run_b' }));
  fireEvent.focus(window);
  await user.click(await screen.findByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull());
  fireEvent.pointerDown(document.body);
  expect(screen.getByLabelText('Set name')).toHaveValue('Weekly');
  expect(screen.getByRole('checkbox', { name: 'run_b' })).toBeChecked();
});
