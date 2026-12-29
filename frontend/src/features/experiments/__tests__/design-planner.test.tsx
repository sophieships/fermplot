import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, expectTypeOf, it, vi } from 'vitest';
import { deferredReply, type Reply, typedResponse } from '@/__tests__/fetch-stub';
import { jsonResponse } from '@/__tests__/json-response';
import type { DesignProposalPreview, SizingRead } from '@/lib/api/endpoints/design-planner';
import { experiment, plan } from './analysis-plan-fixtures';
import { lateBody } from './api-fixtures';
import {
  cells,
  changeCapabilities,
  design,
  factors,
  field,
  homePage,
  pressure,
  proposal,
  renderPlanner,
  unit,
} from './design-planner-fixtures';
import { factor, id, snapshot } from './experiment-design-fixtures';

function response(
  proposals = [proposal],
  etag = snapshot.etag,
  scale: 'raw' | 'log' | null = null
) {
  return typedResponse(
    {
      proposals,
      digest: 'd'.repeat(64),
      remaining_capacity: 0,
      existing_count: 0,
      contributing_count: 0,
      pending_unit_ids: [],
      missing_unit_ids: [],
      missing_settings: [],
      response_scale: scale,
      prediction_block: null,
      baseline: null,
      warnings: [],
    } satisfies DesignProposalPreview,
    { headers: { ETag: 'W/' + etag } }
  );
}

function openPlanner(preview: Reply<DesignProposalPreview> = () => response(), axes = factors) {
  return renderPlanner('preview', preview, axes);
}

function fill() {
  field(/Temperature Low/, '1');
  field(/Temperature High/, '2');
  field(/Pressure Low/, '100000000');
  field(/Pressure High/, '100000000.000000000000000002');
  field(/Pressure Increment/, '0.000000000000000001');
  field(/Noise/, '2');
  field(/Meaningful/, '6');
}
function compare() {
  fireEvent.click(screen.getByRole('button', { name: 'Compare designs' }));
}

it('lets an unnamed response change scale in fixed-count comparisons', async () => {
  const { requests } = await openPlanner(() => response([proposal], snapshot.etag, 'raw'));
  fireEvent.click(screen.getByRole('button', { name: 'How many runs?' }));
  field(/Analysis scale/, 'log');
  fireEvent.click(screen.getByRole('button', { name: 'Compare a fixed count' }));
  expect(screen.getByLabelText(/Analysis scale/)).toHaveValue('log');
  fill();
  field(/Analysis scale/, 'raw');
  expect(screen.getByLabelText(/Noise/)).toHaveValue(null);
  expect(screen.getByLabelText(/Meaningful/)).toHaveValue(null);
  fill();
  compare();
  await screen.findByRole('radio');
  expect(requests[0].body).toMatchObject({ analysis_scale: 'raw' });
  field(/Analysis scale/, '');
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.getByLabelText(/Analysis scale/)).not.toBeRequired();
});

it('compares the entered count as a viewer and preserves the exact grid and run order', async () => {
  const { requests } = await openPlanner();
  expect(screen.getByRole('group', { name: /Assumed response/ })).toBeVisible();
  fill();
  field(/Reserve for confirmation/, '2');
  field(/Run order seed/, '43');
  field(/Center runs/, '2');
  field(/Center placement/, 'spaced');
  compare();
  const sheet = await screen.findByRole('table', { name: 'Ordered settings' });
  expect(screen.queryByRole('button', { name: 'Review adoption' })).toBeNull();
  expect(requests[0].body).toEqual({
    factors: [
      { factor_id: id, low: '1', high: '2', step: null },
      {
        factor_id: pressure,
        low: '100000000',
        high: '100000000.000000000000000002',
        step: '0.000000000000000001',
      },
    ],
    term: [id],
    model: 'main_effects',
    interaction_factor_ids: [],
    noise: 2,
    effect: 3,
    count: 10,
    centers: 2,
    capacity: 12,
    reserve: 2,
    placement: 'spaced',
    seed: 43,
  });
  expect(within(sheet).getByRole('columnheader', { name: /Pressure \(kPa\)/ })).toBeVisible();
  const first = within(sheet).getAllByRole('row')[1];
  expect(within(first).getByRole('rowheader')).toHaveTextContent('1');
  expect(cells(first)).toEqual(['2', '2', '100000000.000000000000000002', 'No']);
});

it('keeps ranges but clears assumptions when the response or its units change', async () => {
  const { client, requests } = await openPlanner(
    vi
      .fn()
      .mockImplementationOnce(() => response([proposal], snapshot.etag, 'raw'))
      .mockImplementationOnce(() => response([proposal], snapshot.etag, 'log'))
  );
  const titer = { id, label: 'Titer', scale: 'raw', unit_symbol: 'g/L', retired: false } as const;
  const yieldRate = { ...titer, id: pressure, label: 'Yield', scale: 'log', unit_symbol: '%' };
  const queryKey = ['experiment', 'viewer', id, 'design', 'analysis-plan'];
  client.setQueriesData(
    { queryKey },
    {
      etag: snapshot.etag,
      data: {
        ...plan,
        response_options: [{ ...titer, id: unit, retired: true }, titer, yieldRate],
      },
    }
  );
  const select = await screen.findByRole('combobox', { name: 'Planning response' });
  expect(within(select).getAllByRole('option')).toHaveLength(2);
  expect(select).toHaveDisplayValue('Titer (g/L) · raw scale');
  fill();
  expect(screen.getByLabelText(/Noise .*g\/L/)).toHaveValue(2);
  compare();
  expect(await screen.findByText(/Titer .*raw scale .*residual SD 2/)).toBeVisible();
  field(/Planning response/, pressure);
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.getByLabelText(/Noise .*natural log/)).toHaveValue(null);
  expect(screen.getByLabelText(/Meaningful .*natural log/)).toHaveValue(null);
  field(/Noise/, '0.2');
  field(/Meaningful/, '0.6');
  compare();
  expect(await screen.findByText(/Yield .*natural log scale .*residual SD 0.2/)).toBeVisible();
  expect(requests[1].body).toMatchObject({
    noise: 0.2,
    effect: 0.3,
    response_id: pressure,
  });
  client.setQueriesData(
    { queryKey },
    {
      etag: snapshot.etag,
      data: { ...plan, response_options: [{ ...yieldRate, unit_symbol: 'g/g' }] },
    }
  );
  await screen.findByRole('group', { name: 'Yield (g/g) · natural log scale' });
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.getByLabelText(/Noise/)).toHaveValue(null);
  expect(screen.getByLabelText(/Meaningful/)).toHaveValue(null);
  expect(screen.getByLabelText(/Temperature Low/)).toHaveValue('1');
});

it('uses difference of differences for one interaction and the midpoint gap for a square', async () => {
  const { requests } = await openPlanner();
  fill();
  field(/Planning model/, 'two_factor_interactions');
  field(/Included interactions/, `${id},${pressure}`);
  const change = screen.getByLabelText('Meaningful difference of differences');
  expect(change).toHaveValue(null);
  field(/Meaningful/, '12');
  compare();
  await screen.findByRole('radio', { name: 'Targeted search' });
  expect(requests[0].body).toMatchObject({
    interaction_factor_ids: [id, pressure],
    term: [id, pressure],
    effect: 3,
  });
  field(/Planning model/, 'full_quadratic');
  expect(screen.getByLabelText('Runs including centers')).toHaveValue(10);
  expect(screen.getByLabelText('Center runs')).toHaveValue(2);
  field(/Target term/, `${pressure},${pressure}`);
  expect(screen.getByLabelText('Meaningful curvature')).toHaveAccessibleDescription(
    /midpoint response and the mean .*other factors at their midpoints/
  );
  field(/Meaningful/, '4');
  compare();
  await screen.findByRole('radio', { name: 'Targeted search' });
  expect(requests[1].body).toMatchObject({
    interaction_factor_ids: [],
    term: [pressure, pressure],
    effect: 4,
  });
});

it('keeps manual budgets across models and checks increments, center feasibility and reserve', async () => {
  const { requests } = await openPlanner();
  fill();
  field(/Runs including centers/, '11');
  field(/Center runs/, '1');
  field(/Total capacity/, '13');
  field(/Planning model/, 'full_quadratic');
  field(/Temperature Increment/, '0.3');
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/Temperature.*divide the range/);
  field(/Temperature Increment/, '1');
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/Temperature needs an exact midpoint/);
  field(/Temperature Increment/, '0.5');
  field(/Reserve for confirmation/, '3');
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/fit within total capacity/);
  field(/Reserve for confirmation/, '2');
  compare();
  await screen.findByRole('radio', { name: 'Targeted search' });
  expect(requests).toHaveLength(1);
  expect(requests[0].body).toMatchObject({
    count: 11,
    centers: 1,
    capacity: 13,
  });
});

it('shows bounds for saturated and near-certain power in fixed-count comparisons', async () => {
  await openPlanner(() =>
    response([
      {
        ...proposal,
        metrics: {
          ...proposal.metrics!,
          power: 1,
          worst_loss_full_rank: true,
          worst_loss_power: 0.99999999,
        },
      },
    ])
  );
  fill();
  compare();
  const table = await screen.findByRole('table', { name: 'Power and single-run loss' });
  expect(cells(within(table).getAllByRole('row')[1]).slice(0, 2)).toEqual(['> 99.99%', '> 99.99%']);
});

it('distinguishes lost model rank, missing power, partial precision and unavailable scores', async () => {
  const { user } = await openPlanner(() =>
    response([
      proposal,
      {
        ...proposal,
        key: 'i_optimal',
        metrics: {
          ...proposal.metrics!,
          rank: 2,
          estimable: false,
          power: null,
          worst_loss_estimable: false,
          mean_prediction_se: null,
          confounded_terms: ['X1', 'X2'],
        },
        efficiency: null,
      },
      {
        ...proposal,
        key: 'd_optimal',
        metrics: null,
        warnings: ['Insufficient distinct settings.'],
        efficiency: null,
      },
    ])
  );
  fill();
  compare();
  const table = await screen.findByRole('table', { name: 'Power and single-run loss' });
  const rows = within(table).getAllByRole('row');
  expect(cells(rows[1])).toEqual(['92%', 'Rank deficient', '3 / 3', '5', 'Yes', 'Yes', 'No']);
  expect(rows[2]).toHaveTextContent(/Not estimable/);
  expect(rows[3]).toHaveTextContent(/Scores unavailable/);
  expect(screen.getByText(/Insufficient distinct settings/)).toBeVisible();
  await user.click(screen.getByText('Coefficient and mean-response precision'));
  const errors = screen.getByRole('table', { name: 'Standard errors' });
  expect(cells(within(errors).getAllByRole('row')[2]).slice(0, 3)).toEqual([
    'Not estimable',
    '0.5',
    'Unavailable',
  ]);
  await user.click(screen.getByText('Efficiency lower bounds'));
  expect(screen.getByText(/Shared pool of 6 settings.*fixed \(centers\)/)).toBeVisible();
  expect(screen.getByText('≥ 99.9%')).toBeVisible();
  await user.click(within(rows[1]).getByRole('radio'));
  await user.keyboard('{ArrowDown}');
  expect(screen.getByRole('heading', { name: 'Run sheet · I-optimal search' })).toBeVisible();
});

it('ignores late answers after editing and clears the selection on a new preview', async () => {
  const late = lateBody(response());
  const preview = vi
    .fn()
    .mockReturnValueOnce(late.response)
    .mockImplementation(() => response([proposal, { ...proposal, key: 'd_optimal' }]));
  const { requests, user } = await openPlanner(preview);
  fill();
  compare();
  await waitFor(() => expect(requests).toHaveLength(1));
  field(/Noise/, '3');
  expect(requests[0].signal?.aborted).toBe(true);
  compare();
  await user.click(await screen.findByRole('radio', { name: 'D-optimal search' }));
  await late.deliver();
  expect(screen.getByRole('radio', { name: 'D-optimal search' })).toBeChecked();
  compare();
  expect(await screen.findByRole('radio', { name: 'Targeted search' })).toBeChecked();
  field(/Noise/, '2');
  expect(screen.queryByRole('region', { name: 'Design comparison' })).toBeNull();
});

it('keeps a running comparison and selected sheet across tab switches', async () => {
  const pending = deferredReply<DesignProposalPreview>();
  const { requests, user } = await openPlanner(() => pending.promise);
  fill();
  compare();
  const tab = (name: string) => user.click(screen.getByRole('tab', { name }));
  await tab('Factors');
  expect(requests[0].signal?.aborted).toBe(false);
  await act(async () => pending.resolve(response([proposal, { ...proposal, key: 'd_optimal' }])));
  await tab('Planner');
  await user.click(await screen.findByRole('radio', { name: 'D-optimal search' }));
  await tab('Factors');
  await tab('Planner');
  expect(screen.getByRole('radio', { name: 'D-optimal search' })).toBeChecked();
});

it('blocks comparison during staggered reads and keeps compatible inputs', async () => {
  const etag = `"experiment:${id}:2"`;
  const { client, requests, rerender } = await openPlanner(() =>
    response([proposal], requests.length === 1 ? snapshot.etag : etag)
  );
  fill();
  compare();
  await screen.findByRole('radio');
  const key = ['experiment', 'viewer', id, 'design'];
  client.setQueriesData({ queryKey: [...key, 'analysis-plan'] }, { etag, data: plan });
  await screen.findByRole('button', { name: 'Refresh design' });
  expect(screen.queryByRole('radio')).toBeNull();
  const button = screen.getByRole('button', { name: 'Compare designs' });
  expect(button).toBeDisabled();
  rerender(design({ ...experiment, record_revision: '2' }));
  expect(button).toBeDisabled();
  client.setQueriesData(
    { queryKey: ['experiment', 'viewer', id, 'response-input-runs'] },
    homePage({ ...experiment, record_revision: '2' })
  );
  client.setQueriesData(
    { queryKey: [...key, 'factors'] },
    { etag, data: { ...snapshot.data, factors, total: 2 } }
  );
  await waitFor(() => expect(button).toBeEnabled());
  expect(screen.getByLabelText(/Noise/)).toHaveValue(2);
  expect(screen.getByLabelText(/Pressure Increment/)).toHaveValue('0.000000000000000001');
  expect(screen.queryByRole('radio')).toBeNull();
  compare();
  await screen.findByRole('radio');
});

it('withdraws results on experiment and factor changes and rejects a newer preview revision', async () => {
  const { client, rerender } = await openPlanner(
    vi
      .fn()
      .mockImplementationOnce(() => response())
      .mockImplementationOnce(() => response())
      .mockImplementation(() => response([proposal], `"experiment:${id}:2"`))
  );
  fill();
  compare();
  await screen.findByRole('radio');
  rerender(design({ ...experiment, context_revision: '2' }));
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.getByRole('button', { name: 'Compare designs' })).toBeDisabled();
  client.setQueriesData(
    { queryKey: ['experiment', 'viewer', id, 'response-input-runs'] },
    homePage({ ...experiment, context_revision: '2' })
  );
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Compare designs' })).toBeEnabled()
  );
  compare();
  await screen.findByRole('radio');
  client.setQueriesData(
    { queryKey: ['experiment', 'viewer', id, 'design', 'factors'] },
    { ...snapshot, data: { ...snapshot.data, factors: [{ ...factor, name: 'New setting' }] } }
  );
  expect(await screen.findByLabelText(/New setting Low/)).toHaveValue('');
  expect(screen.queryByRole('radio')).toBeNull();
  field(/New setting Low/, '1');
  field(/New setting High/, '2');
  field(/Noise/, '1');
  field(/Meaningful/, '2');
  compare();
  expect(await screen.findByRole('button', { name: 'Refresh design' })).toBeVisible();
  expect(screen.queryByRole('radio')).toBeNull();
});

it('withdraws inputs and prior results on hidden access', async () => {
  const { user } = await openPlanner(
    vi
      .fn()
      .mockImplementationOnce(() => response())
      .mockImplementation(() => jsonResponse({ detail: { code: 'not_found' } }, { status: 404 }))
  );
  fill();
  compare();
  await screen.findByRole('radio');
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/design is unavailable/);
  await user.click(screen.getByRole('tab', { name: 'Factors' }));
  await user.click(screen.getByRole('tab', { name: 'Planner' }));
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.queryByLabelText(/Temperature Low/)).toBeNull();
});

it('restricts larger models to one pair and starts with room for residual error', async () => {
  const axes = Array.from({ length: 11 }, (_, index) => ({
    ...factor,
    id: String(index + 1),
    name: `Factor ${index + 1}`,
    position: index + 1,
  }));
  await openPlanner(undefined, axes);
  expect(screen.getByLabelText(/Factor 11 High/)).toBeVisible();
  expect(screen.queryByRole('option', { name: 'Full quadratic' })).toBeNull();
  field(/Planning model/, 'two_factor_interactions');
  expect(screen.getByLabelText('Runs including centers')).toHaveValue(16);
  expect(screen.queryByRole('option', { name: 'All pairs' })).toBeNull();
  field(/Included interactions/, '2,11');
  expect(screen.getByLabelText('Target term')).toHaveDisplayValue('Factor 2 × Factor 11');
});

it('keeps history available outside preview states and withdraws Planner on lost read access', async () => {
  const { client, rerender } = await openPlanner();
  for (const study of [
    { ...experiment, status: 'active' as const, run_count: 0 },
    { ...experiment, run_count: 1 },
    { ...experiment, status: 'completed' as const, planned_unit_count: 1 },
    { ...experiment, status: 'archived' as const, planned_unit_count: 1 },
  ]) {
    rerender(design(study));
    expect(screen.getByRole('button', { name: 'Adoption history' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Compare designs' })).toBeNull();
  }
  await changeCapabilities(client, () => false);
  rerender(design({ ...experiment, planned_unit_count: 1 }));
  expect(screen.queryByRole('tab', { name: 'Planner' })).toBeNull();
  expect(screen.getByRole('tab', { name: 'Factors' })).toHaveAttribute('aria-selected', 'true');
});

it('keeps an estimable target distinct from unavailable power in a saturated model', async () => {
  const saturated = {
    ...proposal,
    metrics: { ...proposal.metrics!, residual_df: 0, power: null, worst_loss_estimable: false },
    warnings: ['No residual degrees of freedom remain for estimating noise.'],
  };
  await openPlanner(() => response([saturated, { ...saturated, key: 'full_factorial' }]));
  fill();
  compare();
  const table = await screen.findByRole('table', { name: 'Power and single-run loss' });
  expect(screen.getByText(/No residual degrees of freedom/)).toBeVisible();
  expect(cells(within(table).getAllByRole('row')[1])).toEqual([
    'No residual df',
    'Not estimable',
    '3 / 3',
    '0',
    'Yes',
    'No',
    'No',
  ]);
});

it('lets each planner route answer only with its own document', () => {
  type Call = Parameters<typeof renderPlanner>;
  expectTypeOf<['preview', Reply<DesignProposalPreview>]>().toExtend<Call>();
  expectTypeOf<['sizing', Reply<SizingRead>]>().toExtend<Call>();
  expectTypeOf<['preview', Reply<SizingRead>]>().not.toExtend<Call>();
  expectTypeOf<['sizing', Reply<DesignProposalPreview>]>().not.toExtend<Call>();
});
