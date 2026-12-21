import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import type { SizingRead } from '@/lib/api/endpoints/design-planner';
import { experiment, plan } from './analysis-plan-fixtures';
import { cells, design, field, homePage, pressure, renderPlanner } from './design-planner-fixtures';
import { id, snapshot } from './experiment-design-fixtures';

function openSizing() {
  fireEvent.click(screen.getByRole('button', { name: 'How many runs?' }));
  field(/Temperature Low/, '-1');
  field(/Temperature High/, '1');
  field(/Pressure Low/, '-1');
  field(/Pressure High/, '1');
  field(/Planning model/, 'two_factor_interactions');
  field(/Total capacity/, '64');
  field(/Reserve for confirmation/, '4');
}
function detect() {
  openSizing();
  field(/Analysis scale/, 'raw');
  field(/Change to detect/, '2');
  field(/Residual SD 1/, '1');
}
function submit() {
  fireEvent.click(screen.getByRole('button', { name: 'Find run counts' }));
}
const layout = { family: 'full_factorial', allocation: 'balanced', base_count: 4 } as const;
type Metric = NonNullable<SizingRead['intact']['first_found']>['metrics'][number];

function found(order: number[], metrics: Metric[]): SizingRead['intact'] {
  const count = order.length;
  return {
    ranges: [{ first: count, last: count, status: 'qualified' }],
    first_found: {
      count,
      layout,
      metrics,
      remaining_capacity: 60 - count,
      residual_df: count - 4,
      pure_error_df: count - 4,
      lack_of_fit_df: 0,
      loss_status: 'estimable',
      runs: order.map((standard_order) => ({
        standard_order,
        center: false,
        settings: {
          [id]: (standard_order - 1) % 4 < 2 ? '-1' : '1',
          [pressure]: standard_order % 2 ? '-1' : '1',
        },
      })),
    },
  };
}

function response(read = reference, etag = snapshot.etag) {
  return jsonResponse(read, { headers: { ETag: 'W/' + etag } });
}

function requestedInputs([request]: RequestInit[]): SizingRead['inputs'] {
  return JSON.parse(String(request.body));
}

const reference: SizingRead = {
  algorithm_version: 1,
  alpha: 0.05,
  errors: 'independent_gaussian_common_sd',
  scope: 'listed_layouts_only',
  inputs: {
    factors: [id, pressure].map((factor_id) => ({ factor_id, low: '-1', high: '1', step: null })),
    term: [id],
    model: 'two_factor_interactions',
    interaction_factor_ids: [],
    capacity: 64,
    reserve: 4,
    seed: 1,
    placement: 'random',
    analysis_scale: 'raw',
    noise: [1],
    pilot: null,
    target: 0.8,
    goal: { kind: 'detection', change: 2 },
  },
  layouts: [layout],
  contrast: 'high_minus_low',
  coefficient_multiplier: 2,
  count_limit: 128,
  scenarios: [{ source: 'declared', sd: 1 }],
  intact: found(
    [8, 12, 1, 9, 6, 7, 4, 11, 5, 2, 10, 3],
    [
      {
        standard_error: 0.5773502692,
        probability: 0.8572901105,
        worst_loss_standard_error: 0.6123724357,
        worst_loss_probability: 0.799111596,
      },
    ]
  ),
  any_one_loss: found(
    [9, 13, 1, 12, 6, 4, 7, 8, 11, 5, 2, 10, 3],
    [
      {
        standard_error: 0.5590169944,
        probability: 0.8882548361,
        worst_loss_standard_error: 0.5951190357,
        worst_loss_probability: 0.8362677907,
      },
    ]
  ),
};

it('sizes the four-cell endpoint contrast and shows each qualifying allocation in execution order', async () => {
  const { requests, user } = await renderPlanner('sizing', () => response());
  detect();
  const status = within(screen.getByRole('region', { name: 'Run planner' })).getByRole('status');
  submit();
  const counts = await screen.findByRole('region', { name: 'Run counts' });
  expect(
    within(counts).getByRole('heading', { name: 'First qualifying counts among searched layouts' })
  ).toBeVisible();
  expect(requestedInputs(requests)).toEqual({
    factors: [
      { factor_id: id, low: '-1', high: '1', step: null },
      { factor_id: pressure, low: '-1', high: '1', step: null },
    ],
    model: 'two_factor_interactions',
    interaction_factor_ids: [],
    term: [id],
    goal: { kind: 'detection', change: 2 },
    analysis_scale: 'raw',
    noise: [1],
    pilot: null,
    target: 0.8,
    capacity: 64,
    reserve: 4,
    seed: 1,
    placement: 'random',
  });
  expect(counts).toHaveTextContent(/Target 80%.*4 reserved for confirmation/);
  expect(status).toHaveTextContent(/All runs intact.*12 runs.*Any one run missing.*13 runs/);
  expect(counts).toHaveTextContent(/All runs intact · First found · 12 runs.*4 settings × 3 runs/);
  expect(within(counts).getByRole('region', { name: 'All runs intact' })).toHaveTextContent(
    'Would leave 48 slots'
  );
  expect(counts).toHaveTextContent(
    /Any one run missing · First found · 13 runs.*4 settings × 3 runs \+ 1 extra run/
  );
  expect(counts).toHaveTextContent(
    /residual 9 · pure error 9 · lack of fit 0 · residual after one loss 8/
  );
  const tables = within(counts).getAllByRole('table', { name: /contrast by residual SD/ });
  expect(cells(within(tables[0]).getAllByRole('row')[1])).toEqual([
    '85.73%',
    '79.91%',
    '0.5774',
    '0.6124',
  ]);
  expect(cells(within(tables[1]).getAllByRole('row')[1])).toEqual([
    '88.83%',
    '83.63%',
    '0.559',
    '0.5951',
  ]);
  await user.click(screen.getByText('Ordered settings · Any one run missing'));
  const sheet = screen.getByRole('table', { name: /Ordered settings · Any one run missing/ });
  expect(cells(within(sheet).getAllByRole('row')[1])).toEqual(['9', '-1', '-1', 'No']);
  field(/Residual SD 1/, '1.25');
  expect(counts).not.toBeInTheDocument();
  expect(status).toBeEmptyDOMElement();
});

it.each([
  ['95.125', 'Target 95.125%'],
  ['99.999', 'Target 99.999%'],
])('bounds extreme estimates and preserves an entered %s%% target', async (target, expected) => {
  const { requests } = await renderPlanner('sizing', () =>
    response({
      ...reference,
      inputs: requestedInputs(requests),
      intact: found(
        [5, 3, 1, 6, 4, 2],
        [
          {
            standard_error: 0.1,
            probability: 0.99999999,
            worst_loss_standard_error: 10,
            worst_loss_probability: 0.00000001,
          },
        ]
      ),
      any_one_loss: {
        first_found: null,
        ranges: [{ first: 6, last: 60, status: 'below_target' }],
      },
    })
  );
  detect();
  field(/Target power/, target);
  submit();
  const counts = await screen.findByRole('region', { name: 'Run counts' });
  expect(counts).toHaveTextContent(expected);
  const table = within(counts).getByRole('table', { name: /contrast by residual SD/ });
  expect(cells(within(table).getAllByRole('row')[1])).toEqual([
    '> 99.99%',
    '< 0.01% · Below target',
    '0.1',
    '10',
  ]);
});

it('keeps worst-loss power just below the target distinct from the target', async () => {
  const intact = reference.intact.first_found!;
  await renderPlanner('sizing', () =>
    response({
      ...reference,
      intact: {
        ...reference.intact,
        first_found: {
          ...intact,
          metrics: [{ ...intact.metrics[0], worst_loss_probability: 0.79996 }],
        },
      },
    })
  );
  detect();
  submit();
  const counts = await screen.findByRole('region', { name: 'Run counts' });
  expect(counts).toHaveTextContent('Target 80%');
  const table = within(counts).getByRole('table', { name: /All runs intact · contrast/ });
  expect(cells(within(table).getAllByRole('row')[1])[1]).toBe('79.996%');
});

it('reports an unresolved comparison separately from counts outside the catalog', async () => {
  const result: SizingRead['intact'] = {
    first_found: null,
    ranges: [
      { first: 1, last: 4, status: 'insufficient_df' },
      { first: 5, last: 127, status: 'below_target' },
      { first: 128, last: 128, status: 'unresolved' },
      { first: 129, last: 130, status: 'limit_exhausted' },
    ],
  };
  const { requests } = await renderPlanner('sizing', () =>
    response({
      ...reference,
      inputs: requestedInputs(requests),
      intact: result,
      any_one_loss: result,
    })
  );
  detect();
  field(/Target power/, '99.99999999999999');
  field(/Total capacity/, '134');
  submit();
  const counts = await screen.findByRole('region', { name: 'Run counts' });
  expect(counts).toHaveTextContent('Target 99.99999999999999%');
  expect(counts).toHaveTextContent(/All runs intact · No qualifying count found/);
  expect(counts).toHaveTextContent(
    /5–127 · No listed layout met all probability and rank requirements/
  );
  expect(counts).toHaveTextContent(/128 · Numerically unresolved/);
  expect(counts).toHaveTextContent(/129–130 · Unchecked beyond the catalog limit/);
});

it('limits the midpoint requirement to the catalog layouts', async () => {
  const result: SizingRead['intact'] = {
    first_found: null,
    ranges: [{ first: 7, last: 60, status: 'midpoint_unavailable' }],
  };
  await renderPlanner('sizing', () =>
    response({
      ...reference,
      inputs: { ...reference.inputs, model: 'full_quadratic' },
      layouts: [],
      intact: result,
      any_one_loss: result,
    })
  );
  detect();
  field(/Planning model/, 'full_quadratic');
  field(/Temperature High/, '2');
  field(/Temperature Increment/, '1');
  submit();
  const counts = await screen.findByRole('region', { name: 'Run counts' });
  expect(counts).toHaveTextContent('The grid excludes a midpoint required by the catalog layouts');
});

it('uses an explicit pilot assumption, one-sided confidence and a separate upper SD scenario', async () => {
  const { requests, user } = await renderPlanner('sizing', () =>
    response({
      ...reference,
      inputs: requestedInputs(requests),
      scenarios: [
        ...reference.scenarios,
        { source: 'pilot', sd: 0.9 },
        { source: 'pilot_upper', sd: 1.2581797582 },
      ],
      intact: found(
        [3, 11, 1, 15, 7, 6, 4, 9, 8, 12, 16, 2, 13, 14, 10, 5],
        [
          {
            standard_error: 0.5,
            probability: 0.9557757551,
            worst_loss_standard_error: 0.5204164999,
            worst_loss_probability: 0.9370892587,
          },
          {
            standard_error: 0.45,
            probability: 0.9824365354,
            worst_loss_standard_error: 0.46837485,
            worst_loss_probability: 0.9722222927,
          },
          {
            standard_error: 0.6290898791,
            probability: 0.830706308,
            worst_loss_standard_error: 0.654777506,
            worst_loss_probability: 0.7938990984,
          },
        ]
      ),
      any_one_loss: found(
        [11, 6, 16, 15, 10, 1, 9, 14, 4, 7, 12, 13, 8, 2, 17, 3, 5],
        [
          {
            standard_error: 0.4873397172,
            probability: 0.9660414563,
            worst_loss_standard_error: 0.5082650227,
            worst_loss_probability: 0.9499698273,
          },
          {
            standard_error: 0.4386057455,
            probability: 0.9875423624,
            worst_loss_standard_error: 0.4574385205,
            worst_loss_probability: 0.9793928669,
          },
          {
            standard_error: 0.6131609676,
            probability: 0.8539157768,
            worst_loss_standard_error: 0.6394887634,
            worst_loss_probability: 0.8185479879,
          },
        ]
      ),
    })
  );
  detect();
  await user.click(
    screen.getByRole('checkbox', { name: /independent Gaussian pilot.*variance transfers/ })
  );
  field(/Pilot residual SD/, '0.9');
  field(/Pilot residual df/, '6');
  field(/One-sided confidence/, '50');
  submit();
  expect(await screen.findByRole('alert')).toHaveTextContent(/strictly between 50% and 100%/);
  field(/One-sided confidence/, '80.000001');
  submit();
  const loss = await screen.findByRole('region', { name: 'Any one run missing' });
  expect(requestedInputs(requests)).toMatchObject({
    noise: [1],
    pilot: {
      assumption: 'independent_transferable_gaussian',
      sd: 0.9,
      df: 6,
      confidence: 0.80000001,
    },
  });
  const rows = within(loss).getAllByRole('row');
  expect(rows[3]).toHaveTextContent(/1.258.*Pilot upper limit \(80.000001%\)/);
  expect(cells(rows[3])).toEqual(['85.39%', '81.85%', '0.6132', '0.6395']);
  field(/Pilot residual df/, '8');
  expect(loss).not.toBeInTheDocument();
});

it('requires a scale, an interior equivalence alternative and room after confirmation', async () => {
  const { requests } = await renderPlanner('sizing', () => response());
  openSizing();
  expect(screen.getByLabelText(/Analysis scale/)).toBeRequired();
  submit();
  expect(requests).toHaveLength(0);
  field(/Analysis scale/, 'log');
  field(/Goal/, 'equivalence');
  field(/Included interactions/, `${id},${pressure}`);
  expect(screen.getByLabelText(/True difference.*natural log/)).toHaveAccessibleDescription(
    /high-minus-low.*minus.*midpoints/
  );
  field(/Equivalence margin/, '1');
  field(/True difference/, '-1');
  field(/Residual SD 1/, '0.5');
  submit();
  expect(await screen.findByRole('alert')).toHaveTextContent(/strictly inside/);
  field(/True difference/, '-0.25');
  field(/Total capacity/, '4');
  submit();
  expect(await screen.findByRole('alert')).toHaveTextContent(/one run after/);
  field(/Total capacity/, '64');
  submit();
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requestedInputs(requests)).toMatchObject({
    interaction_factor_ids: [id, pressure],
    term: [id, pressure],
    goal: { kind: 'equivalence', margin: 1, true_difference: -0.25 },
    analysis_scale: 'log',
    noise: [0.5],
  });
});

it('keeps keyboard focus on the residual SD inputs when adding or removing scenarios', async () => {
  const { user } = await renderPlanner('sizing', () => response());
  detect();
  for (const index of [2, 3, 4]) {
    screen.getByRole('button', { name: 'Add SD' }).focus();
    await user.keyboard('{Enter}');
    expect(screen.getByLabelText(`Residual SD ${index}`)).toHaveFocus();
  }
  for (const index of [4, 3, 2]) {
    await user.tab();
    expect(screen.getByRole('button', { name: `Remove SD ${index}` })).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(screen.getByLabelText(`Residual SD ${index - 1}`)).toHaveFocus();
  }
});

it('sends a precision target for curvature on the selected response scale and clears incompatible assumptions', async () => {
  const { client, requests } = await renderPlanner('sizing', () => response());
  const titer = { id, label: 'Titer', unit_symbol: 'g/L', scale: 'raw', retired: false };
  const yieldRate = { ...titer, id: pressure, label: 'Yield', unit_symbol: '%', scale: 'log' };
  client.setQueriesData(
    { queryKey: ['experiment', 'viewer', id, 'design', 'analysis-plan'] },
    {
      etag: snapshot.etag,
      data: { ...plan, response_options: [titer, yieldRate] },
    }
  );
  await screen.findByRole('combobox', { name: 'Planning response' });
  openSizing();
  field(/Planning model/, 'full_quadratic');
  field(/Target term/, `${id},${id}`);
  field(/Goal/, 'precision');
  field(/Target probability/, '90');
  expect(screen.getByLabelText(/half-width.*g\/L/)).toHaveAccessibleDescription(
    /Average.*minus the midpoint/
  );
  field(/half-width/, '1');
  field(/Center placement/, 'spaced');
  field(/Run order seed/, '42');
  field(/Residual SD 1/, '1');
  for (const value of ['2', '3', '4']) {
    fireEvent.click(screen.getByRole('button', { name: 'Add SD' }));
    field(new RegExp('Residual SD ' + value), value);
  }
  expect(screen.queryByRole('button', { name: 'Add SD' })).toBeNull();
  submit();
  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requestedInputs(requests)).toMatchObject({
    term: [id, id],
    model: 'full_quadratic',
    analysis_scale: 'raw',
    goal: { kind: 'precision', half_width: 1 },
    target: 0.9,
    noise: [1, 2, 3, 4],
    placement: 'spaced',
    seed: 42,
  });
  fireEvent.click(screen.getByRole('button', { name: 'Remove SD 2' }));
  expect(screen.getByLabelText(/Residual SD 2/)).toHaveValue(3);
  field(/Planning response/, pressure);
  expect(screen.getByLabelText(/half-width.*natural log/)).toHaveValue(null);
  expect(screen.getByLabelText(/Residual SD 1/)).toHaveValue(null);
  expect(screen.getByLabelText(/Run order seed/)).toHaveValue(42);
});

it('retains the latest sizing draft across tabs and discards late, edited and mismatched results', async () => {
  const pending = Promise.withResolvers<Response>();
  const preview = vi
    .fn()
    .mockReturnValueOnce(pending.promise)
    .mockImplementationOnce(() => response())
    .mockImplementation(() => response(reference, `"experiment:${id}:2"`));
  const { requests, user, rerender, client } = await renderPlanner('sizing', preview);
  detect();
  submit();
  await waitFor(() => expect(requests).toHaveLength(1));
  field(/Target power/, '85');
  expect(requests[0].signal?.aborted).toBe(true);
  await act(async () => pending.resolve(response()));
  expect(screen.queryByRole('region', { name: 'Run counts' })).toBeNull();
  field(/Target power/, '80');
  submit();
  await screen.findByRole('region', { name: 'Run counts' });
  const tab = (name: string) => user.click(screen.getByRole('tab', { name }));
  await tab('Factors');
  await tab('Planner');
  expect(screen.getByRole('region', { name: 'Run counts' })).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Compare a fixed count' }));
  expect(screen.getByLabelText(/Meaningful/)).toHaveValue(2);
  await user.click(screen.getByRole('button', { name: 'How many runs?' }));
  expect(screen.getByLabelText(/Residual SD 1/)).toHaveValue(1);
  expect(screen.queryByRole('region', { name: 'Run counts' })).toBeNull();
  rerender(design({ ...experiment, context_revision: '2' }));
  client.setQueriesData(
    { queryKey: ['experiment', 'viewer', id, 'response-input-runs'] },
    homePage({ ...experiment, context_revision: '2' })
  );
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Find run counts' })).toBeEnabled()
  );
  submit();
  await screen.findByRole('button', { name: 'Refresh design' });
  expect(requests).toHaveLength(3);
  expect(screen.queryByRole('region', { name: 'Run counts' })).toBeNull();
});

it('allows pilot-only sizing and rejects an unversioned answer', async () => {
  const { requests, user } = await renderPlanner('sizing', () => jsonResponse(reference));
  openSizing();
  field(/Analysis scale/, 'raw');
  field(/Change to detect/, '2');
  await user.click(screen.getByRole('checkbox', { name: /independent Gaussian pilot/ }));
  field(/Pilot residual SD/, '0.9');
  field(/Pilot residual df/, '6');
  field(/One-sided confidence/, '80');
  submit();
  expect(await screen.findByRole('alert')).toHaveTextContent(/current experiment revision/);
  expect(requestedInputs(requests)).toMatchObject({
    noise: [],
    pilot: { sd: 0.9, df: 6, confidence: 0.8 },
  });
  expect(screen.queryByRole('region', { name: 'Run counts' })).toBeNull();
});

it('keeps the entered interaction change across questions and clears it when switching scales', async () => {
  const { requests } = await renderPlanner('sizing', () => jsonResponse(reference));
  field(/Planning model/, 'two_factor_interactions');
  field(/Included interactions/, `${id},${pressure}`);
  field(/Noise/, '1');
  field(/Meaningful difference of differences/, '4');
  openSizing();
  field(/Analysis scale/, 'raw');
  expect(screen.getByLabelText(/Change to detect/)).toHaveValue(4);
  submit();
  await screen.findByRole('alert');
  expect(requestedInputs(requests)).toMatchObject({
    goal: { kind: 'detection', change: 4 },
    term: [id, pressure],
    noise: [1],
  });
  field(/Analysis scale/, 'log');
  expect(screen.getByLabelText(/Change to detect/)).toHaveValue(null);
  expect(screen.getByLabelText(/Residual SD 1/)).toHaveValue(null);
  expect(screen.getByLabelText(/Temperature High/)).toHaveValue('1');
});
