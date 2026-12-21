import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import type { AdoptedDesign, DesignProposalPreview } from '@/lib/api/endpoints/design-planner';
import type { Factor } from '@/lib/api/endpoints/experiment-design';
import { experiment, plan } from './analysis-plan-fixtures';
import {
  cells,
  design,
  factors,
  field,
  homePage,
  pressure,
  proposal,
  renderPlanner,
  scientist,
  unit,
} from './design-planner-fixtures';
import { factor, id, snapshot } from './experiment-design-fixtures';

const labels = ['1', '01', '10'];
function strain(levels = labels): Factor {
  const properties = { name: 'Strain', kind: 'categorical' } as const;
  return {
    ...factor,
    ...properties,
    active_version: { ...factor.active_version, ...properties, dimensionless: false, levels },
  };
}
const pair = ['01', '1'];
const interaction = [pressure, id];
const axes = [strain(), factors[1]];
type Mixed = NonNullable<DesignProposalPreview['proposals'][number]['mixed']>;
const intact: Mixed['intact'] = {
  rank: 6,
  residual_df: 6,
  standard_errors: [1, 1, 0.70710678, 0.70710678],
  target_estimable: true,
  target_pointwise_power: 0.39106067,
  target_support: ['tested', 'tested', 'tested', 'tested'],
};
const lost: Mixed['losses'][number] = {
  settings: { [id]: '01', [pressure]: '4' },
  replicates: 2,
  support_after_all_runs_lost: 'not_estimable',
  one_run: {
    ...intact,
    residual_df: 5,
    standard_errors: [1.11803399, 1, 0.70710678, 0.8660254],
    target_pointwise_power: 0.30712717,
  },
  all_runs: {
    ...intact,
    rank: 5,
    residual_df: 5,
    standard_errors: [null, 1, 0.70710678, null],
    target_estimable: false,
    target_pointwise_power: null,
    target_support: ['tested', 'not_estimable', 'tested', 'tested'],
  },
};
const mixed: Mixed = {
  columns: 6,
  intact,
  losses: [lost],
  comparisons: [
    { term: interaction, levels: pair, at: {} },
    { term: interaction, levels: ['10', '1'], at: {} },
    { term: [id], levels: pair, at: { [pressure]: 'low' } },
    { term: [id], levels: pair, at: { [pressure]: 'high' } },
  ],
  target_points: [
    { level: '01', codes: { [pressure]: -1 }, weight: -1 },
    { level: '01', codes: { [pressure]: 1 }, weight: 1 },
    { level: '1', codes: { [pressure]: -1 }, weight: 1 },
    { level: '1', codes: { [pressure]: 1 }, weight: -1 },
  ],
};

function preview(metrics: Mixed | null = mixed, second?: Mixed) {
  return jsonResponse(
    {
      proposals: metrics
        ? [
            {
              ...proposal,
              key: 'crossed_factorial',
              metrics: null,
              efficiency: null,
              mixed: metrics,
              runs: [
                { standard_order: 2, center: true, settings: { [id]: '01', [pressure]: '3' } },
                { standard_order: 1, center: false, settings: { [id]: '1', [pressure]: '2' } },
              ],
            },
            ...(second
              ? [
                  {
                    ...proposal,
                    key: 'crossed_face_centered_ccd',
                    metrics: null,
                    efficiency: null,
                    mixed: second,
                    runs: [
                      { standard_order: 1, center: false, settings: second.losses[0].settings },
                    ],
                  },
                ]
              : []),
          ]
        : [],
      digest: 'd'.repeat(64),
      existing_count: 0,
      contributing_count: 0,
      pending_unit_ids: [],
      missing_unit_ids: [],
      missing_settings: [],
      response_scale: null,
      prediction_block: null,
      baseline: null,
      remaining_capacity: 0,
      warnings: metrics ? [] : ['No complete crossed layout fits. Increase the non-center count.'],
    } satisfies DesignProposalPreview,
    { headers: { ETag: snapshot.etag } }
  );
}

function ranges() {
  field(/Pressure Low/, '2');
  field(/Pressure High/, '4');
}
function target() {
  field(/Planning model/, 'two_factor_interactions');
  field(/Included interactions/, interaction.join(','));
  field(/First level/, '01');
}
function compare() {
  field(/Noise/, '0.7071067811865476');
  field(/Full contrast magnitude/, '2');
  fireEvent.click(screen.getByRole('button', { name: 'Compare designs' }));
}

it('keeps allocation order independent from the first-minus-second comparison on a log scale', async () => {
  const { user, requests } = await renderPlanner('preview', () => preview(), axes);
  const sizing = screen.getByRole('button', { name: 'How many runs?' });
  expect(sizing).toBeDisabled();
  expect(sizing).toHaveAccessibleDescription(/numeric factors only/);
  ranges();
  target();
  await user.selectOptions(screen.getByLabelText('Position 1'), '10');
  expect(screen.getByLabelText('Position 3')).toHaveDisplayValue('1');
  expect(screen.getByLabelText('Subtract level')).toHaveDisplayValue('1');
  field(/Analysis scale/, 'log');
  expect(
    screen.getByLabelText(/Full contrast magnitude .*natural log/)
  ).toHaveAccessibleDescription(
    /Pressure change.*“01” minus the change for “1”.*natural logs of ratios/
  );
  field(/Numeric center runs/, '1');
  compare();
  const sheet = await screen.findByRole('table', { name: 'Ordered settings' });
  expect(JSON.parse(String(requests[0].body))).toEqual({
    factors: [{ factor_id: pressure, low: '2', high: '4', step: null }],
    categorical: { factor_id: id, levels: ['10', '01', '1'], pair: ['01', '1'] },
    term: [pressure, id],
    interaction_factor_ids: [pressure, id],
    model: 'two_factor_interactions',
    capacity: 13,
    count: 13,
    reserve: 0,
    centers: 1,
    seed: 1,
    placement: 'random',
    noise: 0.7071067811865476,
    contrast_size: 2,
  });
  expect(within(sheet).getByRole('columnheader', { name: 'Strain' })).toBeVisible();
  expect(cells(within(sheet).getAllByRole('row')[1])).toEqual(['2', '3', '01', 'Yes']);
  expect(
    screen.getByRole('heading', { name: /Target .*“01” minus the change for “1”/ })
  ).toBeVisible();
  expect(screen.getByText(/whole interaction across labels/)).toBeVisible();
  field(/Subtract level/, '10');
  expect(screen.queryByRole('region', { name: 'Design comparison' })).toBeNull();
  expect(screen.getByLabelText(/Full contrast magnitude/)).toHaveValue(null);
  expect(screen.getByLabelText(/Noise/)).toHaveValue(0.7071067811865476);
});

it('separates lost replicates from rank loss and identifies which conditional comparisons survive', async () => {
  const { user } = await renderPlanner('preview', () => preview(), axes);
  ranges();
  target();
  field(/Analysis scale/, 'raw');
  compare();
  const loss = within(await screen.findByRole('table', { name: 'Target after loss' }));
  expect(cells(loss.getByRole('row', { name: /None/ }))).toEqual([
    '1',
    '39.11%',
    '6 / 6',
    '6',
    'Tested',
  ]);
  expect(cells(loss.getByRole('row', { name: /One replicate/ }))).toEqual([
    '1.118',
    '30.71%',
    '6 / 6',
    '5',
    'Tested',
  ]);
  expect(cells(loss.getByRole('row', { name: /Entire setting/ }))).toEqual([
    'Not estimable',
    'Rank deficient',
    '5 / 6',
    '5',
    'Tested · Not estimable',
  ]);
  expect(screen.getByLabelText('Setting to lose')).toHaveDisplayValue(
    /Strain “01” .*Pressure 4 kPa/
  );
  await user.click(screen.getByText(/Other comparisons/));
  const other = within(screen.getByRole('table', { name: 'Other comparison standard errors' }));
  expect(cells(other.getByRole('row', { name: /“10” minus the change for “1”/ }))).toEqual([
    '1',
    '1',
    '1',
  ]);
  expect(cells(other.getByRole('row', { name: /“01” minus “1” at Pressure low/ }))).toEqual([
    '0.7071',
    '0.7071',
    '0.7071',
  ]);
  await user.click(screen.getByRole('checkbox', { name: /Only non-estimable/ }));
  expect(other.getAllByRole('row')).toHaveLength(2);
  expect(cells(other.getByRole('row', { name: /“01” minus “1” at Pressure high/ }))).toEqual([
    '0.7071',
    '0.866',
    'Not estimable',
  ]);
});

it('shows one loss panel after switching sheets and marks a surviving target despite rank loss', async () => {
  const otherLoss = {
    ...lost,
    settings: { [id]: '10', [pressure]: '2' },
    all_runs: {
      ...lost.all_runs,
      target_estimable: true,
      standard_errors: [1, null, 0.70710678, 0.70710678],
      target_support: intact.target_support,
    },
  };
  const { user } = await renderPlanner(
    'preview',
    () => preview(mixed, { ...mixed, losses: [otherLoss] }),
    axes
  );
  ranges();
  target();
  field(/Analysis scale/, 'raw');
  compare();
  await user.click(await screen.findByRole('radio', { name: 'Crossed factorial' }));
  await user.keyboard('{ArrowDown}');
  expect(screen.getByLabelText('Setting to lose')).toHaveDisplayValue(
    /Strain “10” .*Pressure 2 kPa/
  );
  const row = within(screen.getByRole('table', { name: 'Target after loss' })).getByRole('row', {
    name: /Entire setting/,
  });
  expect(within(row).getByText('Estimable')).toBeVisible();
  expect(within(row).getByText('Rank deficient')).toBeVisible();
  expect(
    within(screen.getByRole('table', { name: 'Ordered settings' })).getByText('10')
  ).toBeVisible();
});

it('distinguishes extrapolation from power withheld for zero residual df', async () => {
  const fit: Mixed['intact'] = {
    ...intact,
    target_support: ['tested', 'hidden_extrapolation', 'tested', 'tested'],
    target_pointwise_power: null,
    residual_df: 0,
  };
  const { user } = await renderPlanner(
    'preview',
    () =>
      preview({
        ...mixed,
        losses: [
          lost,
          {
            ...lost,
            settings: { [id]: '1', [pressure]: '2' },
            all_runs: fit,
            support_after_all_runs_lost: 'hidden_extrapolation',
          },
        ],
      }),
    [strain(['1', '01']), factors[1]]
  );
  ranges();
  target();
  field(/Analysis scale/, 'raw');
  compare();
  expect(
    await screen.findByText(/interaction tests the difference between these two slopes/)
  ).toBeVisible();
  await user.selectOptions(screen.getByLabelText('Setting to lose'), '1');
  const row = within(screen.getByRole('table', { name: 'Target after loss' })).getByRole('row', {
    name: /Entire setting/,
  });
  expect(cells(row)).toEqual([
    '1',
    'No residual df',
    '6 / 6',
    '0',
    'Tested · Hidden extrapolation',
  ]);
  await user.click(screen.getByText('Target means and signed weights'));
  const points = within(screen.getByRole('table', { name: 'Target mean support' }));
  expect(cells(points.getByRole('row', { name: /“01” Pressure high/ }))).toEqual([
    '1',
    'Tested',
    'Tested',
    'Hidden extrapolation',
  ]);
});

it('sends a whole numeric contrast with equal label weights and no pair or coefficient', async () => {
  const { requests } = await renderPlanner('preview', () => preview(null), axes, {
    analysis: {
      ...plan,
      response_options: [{ id, label: 'Yield', unit_symbol: 'g/L', scale: 'raw', retired: false }],
    },
  });
  ranges();
  field(/Runs including centers/, '5');
  expect(screen.getByLabelText(/Full contrast magnitude .*g\/L/)).toHaveAccessibleDescription(
    /Pressure high minus low.*equal weight/
  );
  compare();
  expect(await screen.findByText(/No complete crossed layout fits/)).toBeVisible();
  expect(JSON.parse(String(requests[0].body))).toEqual({
    factors: [{ factor_id: pressure, low: '2', high: '4', step: null }],
    categorical: { factor_id: id, levels: ['1', '01', '10'] },
    term: [pressure],
    interaction_factor_ids: [],
    model: 'main_effects',
    capacity: 5,
    count: 5,
    reserve: 0,
    centers: 0,
    seed: 1,
    placement: 'random',
    noise: 0.7071067811865476,
    contrast_size: 2,
  });
});

it('defines the ordered label difference at numeric midpoints and clears assumptions on rescaling', async () => {
  const { requests } = await renderPlanner('preview', () => preview(null), axes);
  ranges();
  field(/Target term/, id);
  field(/First level/, '10');
  field(/Analysis scale/, 'raw');
  field(/Runs including centers/, '4');
  expect(screen.getByLabelText(/Full contrast magnitude/)).toHaveAccessibleDescription(
    /“10” minus “01” at numeric midpoints/
  );
  compare();
  await screen.findByText(/No complete crossed layout fits/);
  expect(JSON.parse(String(requests[0].body))).toMatchObject({
    term: [id],
    categorical: { pair: ['10', '01'] },
    contrast_size: 2,
  });
  field(/Analysis scale/, 'log');
  expect(screen.getByLabelText(/Noise/)).toHaveValue(null);
  expect(screen.getByLabelText(/Full contrast magnitude/)).toHaveValue(null);
  expect(screen.getByLabelText('First level')).toHaveDisplayValue('10');
});

it('offers only numeric squares and requires a legal center for one-axis curvature', async () => {
  const { requests } = await renderPlanner('preview', () => preview(), axes);
  ranges();
  field(/Planning model/, 'full_quadratic');
  const terms = within(screen.getByLabelText('Target term')).getAllByRole('option');
  expect(terms.map((option) => option.textContent)).toEqual([
    'Pressure',
    'Strain',
    'Pressure × Strain',
    'Pressure²',
  ]);
  field(/Target term/, `${pressure},${pressure}`);
  field(/Analysis scale/, 'raw');
  field(/Numeric center runs/, '0');
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/at least one numeric center/);
  field(/Pressure Increment/, '2');
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/Pressure needs an exact midpoint/);
  expect(requests).toHaveLength(0);
});

it('keeps a four-axis crossing within the catalog limit for six labels', async () => {
  const numeric = ['Pressure', 'Temperature', 'Feed', 'Dose'].map((name, i) => ({
    ...factor,
    id: String(i),
    name,
    position: i + 2,
  }));
  await renderPlanner('preview', () => preview(), [
    strain(['1', '01', '10', 'a', 'b', 'c']),
    ...numeric,
  ]);
  expect(screen.getByLabelText(/Runs including centers/)).toHaveValue(96);
  expect(screen.getByRole('option', { name: /Full quadratic .*exceeds 128 runs/ })).toBeDisabled();
  expect(screen.getByLabelText(/Dose High/)).toBeVisible();
});

it('keeps the mixed draft until the new experiment and home run count agree', async () => {
  const { client, rerender } = await renderPlanner('preview', () => preview(), axes);
  ranges();
  target();
  field(/Analysis scale/, 'raw');
  compare();
  await screen.findByRole('region', { name: 'Design comparison' });
  const etag = `"experiment:${id}:2"`;
  const key = ['experiment', 'viewer', id];
  rerender(design({ ...experiment, record_revision: '2' }));
  await screen.findByRole('button', { name: 'Refresh design' });
  expect(screen.queryByRole('region', { name: 'Design comparison' })).toBeNull();
  expect(screen.getByLabelText('First level')).toHaveValue('01');
  client.setQueriesData({ queryKey: [...key, 'design', 'analysis-plan'] }, { etag, data: plan });
  client.setQueriesData(
    { queryKey: [...key, 'design', 'factors'] },
    {
      etag,
      data: { ...snapshot.data, factors: axes, total: axes.length },
    }
  );
  const button = screen.getByRole('button', { name: 'Compare designs' });
  expect(button).toBeDisabled();
  client.setQueriesData(
    { queryKey: [...key, 'response-input-runs'] },
    homePage({ ...experiment, record_revision: '2' })
  );
  await waitFor(() => expect(button).toBeEnabled());
  expect(screen.getByLabelText('First level')).toHaveValue('01');
  expect(screen.getByLabelText(/Full contrast magnitude/)).toHaveValue(2);
  expect(screen.queryByRole('region', { name: 'Design comparison' })).toBeNull();
});

it.each([{ axes }, { axes: factors }])(
  'withholds initial planning when the only home run is archived',
  async ({ axes }) => {
    const { requests } = await renderPlanner('preview', () => preview(), axes, {
      archivedRuns: 1,
      unavailable: /including archived runs/,
    });
    expect(screen.queryByRole('button', { name: 'Compare designs' })).toBeNull();
    expect(requests).toHaveLength(0);
  }
);

it.each([
  { axes: [strain()], unavailable: /one categorical factor and 1–4 numeric/ },
  {
    axes: [strain(['a', 'b', 'c', 'd', 'e', 'f', 'g']), factors[1]],
    unavailable: /Strain needs 2–6 distinct levels/,
  },
  { axes, unavailable: /Follow-ups and repairs require numeric/, planned: 1 },
])('explains unsupported inputs for $unavailable', async ({ axes, unavailable, planned }) => {
  await renderPlanner('preview', () => preview(), axes, {
    unavailable,
    study: { ...experiment, planned_unit_count: planned ?? 0 },
  });
  expect(screen.queryByRole('button', { name: 'Compare designs' })).toBeNull();
});

it('adopts by intact mixed rank and revisits the original label contrast after the design fills', async () => {
  scientist();
  const deficient = { ...mixed, intact: { ...intact, rank: 5, target_pointwise_power: null } };
  const saved: AdoptedDesign = {
    actor: 'Robin',
    actor_principal_id: unit,
    created_at: '2026-10-24T08:00:00Z',
    reason: 'Measure strain response.',
    record_revision: '2',
    preview_digest: 'd'.repeat(64),
    prior_revision_id: 'plan-1',
    revision_id: 'plan-2',
    prior_captures: {},
    added_unit_ids: ['unit-1', 'unit-2'],
    factor_labels: { [id]: 'Culture', [pressure]: 'Original pressure (kPa)' },
    response_labels: {},
    response_unit_symbol: null,
    response_scale: null,
    warnings: [],
    remaining_capacity: 0,
    existing_count: 0,
    contributing_count: 0,
    baseline: null,
    prediction_block: null,
    missing_unit_ids: [],
    pending_unit_ids: [],
    missing_settings: [],
    request: {
      factors: [{ factor_id: pressure, low: '2', high: '4' }],
      categorical: { factor_id: id, levels: labels, pair },
      term: interaction,
      interaction_factor_ids: interaction,
      model: 'two_factor_interactions',
      count: 12,
      capacity: 12,
      noise: 0.7071067811865476,
      contrast_size: 2,
      seed: 1,
    },
    proposal: {
      ...proposal,
      key: 'crossed_factorial',
      metrics: null,
      mixed,
      efficiency: null,
      runs: [
        { standard_order: 2, center: false, settings: { [pressure]: '4', [id]: '01' } },
        { standard_order: 1, center: false, settings: { [pressure]: '2', [id]: '1' } },
      ],
    },
  };
  const { user, writes, rerender } = await renderPlanner(
    'preview',
    () => preview(mixed, deficient),
    axes,
    {
      apply: () => jsonResponse({ receipt_id: unit, result: { record_revision: '2' } }),
      history: () => jsonResponse({ designs: [saved], limit: 5, total: 1, offset: 0 }),
    }
  );
  ranges();
  target();
  field(/Analysis scale/, 'raw');
  compare();
  await user.click(await screen.findByRole('radio', { name: 'Crossed face-centered composite' }));
  expect(screen.getByText(/requires a scored design/)).toBeVisible();
  await user.click(screen.getByRole('radio', { name: 'Crossed factorial' }));
  await user.click(screen.getByRole('button', { name: 'Review adoption' }));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText(/Two-factor interactions .*Pressure × Strain/)).toBeVisible();
  expect(dialog.getByText(/“01” minus the change for “1”/)).toBeVisible();
  field(/Reason for adoption/, saved.reason);
  await user.click(dialog.getByRole('button', { name: 'Adopt design' }));
  await screen.findByText(/Design adopted/);
  expect(JSON.parse(String(writes[0].body))).toMatchObject({
    key: 'crossed_factorial',
    request: { categorical: { levels: ['1', '01', '10'], pair: ['01', '1'] } },
  });
  rerender(design({ ...experiment, planned_unit_count: 12, record_revision: '2' }));
  expect(await screen.findByText(/Follow-ups and repairs require numeric/)).toBeVisible();
  await user.click(await screen.findByRole('button', { name: /View decision/ }));
  expect(screen.getByText(/Original pressure .*“01” minus the change for “1”/)).toBeVisible();
  expect(screen.getByLabelText('Setting to lose')).toHaveDisplayValue(
    /Culture “01” .*Original pressure/
  );
  const sheet = within(screen.getByRole('table', { name: 'Adopted settings' }));
  expect(sheet.getByText('01')).toBeVisible();
  expect(sheet.getByRole('columnheader', { name: 'Culture' })).toBeVisible();
});
