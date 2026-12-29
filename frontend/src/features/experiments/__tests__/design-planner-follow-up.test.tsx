import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { type Reply, typedResponse } from '@/__tests__/fetch-stub';
import { jsonResponse } from '@/__tests__/json-response';
import type { DesignProposalPreview } from '@/lib/api/endpoints/design-planner';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import { experiment, plan } from './analysis-plan-fixtures';
import {
  cells,
  design,
  factors,
  field,
  pressure,
  proposal,
  renderPlanner,
  scientist,
  unit,
} from './design-planner-fixtures';
import { id, snapshot } from './experiment-design-fixtures';

const planned: PlannedUnit[] = ['Week 2', 'Week 10', 'Week 10', null, null, 'Week 2'].map(
  (block_label, index) => ({
    id: `unit-${index}`,
    position: index + 1,
    label: ['01', '1', 'A', 'B', 'C', 'D'][index],
    current_run_id: index === 5 ? null : `run-${index}`,
    sample_role: 'treatment',
    design_role: index === 1 ? 'center_point' : 'factorial',
    replicate_kind: 'independent',
    block_label,
    replicate_group: null,
    placement: null,
    note: null,
    retired_at: null,
  })
);

const response = {
  id: unit,
  label: 'Titer',
  scale: 'log',
  unit_symbol: 'g/L',
  retired: false,
} as const;
const settings = { [pressure]: '100000000.000000000000000001' };
const baseline = {
  ...proposal.metrics!,
  power: 0.32,
  residual_df: 1,
  worst_loss_estimable: null,
  worst_loss_full_rank: null,
  worst_loss_power: null,
  center_prediction_se: null,
};
const repair = {
  ...proposal,
  key: 'repair',
  runs: [
    { standard_order: 2, settings, center: true },
    { standard_order: 1, settings, center: false },
  ],
  alternative_phase: { ...proposal.metrics!, power: 0.82 },
  alternative_label: 'Same block as Week 10',
  efficiency: { ...proposal.efficiency!, fixed_count: 4, added_count: 1 },
};
function preview(overrides: Partial<DesignProposalPreview> = {}) {
  return typedResponse(
    {
      digest: 'a'.repeat(64),
      existing_count: 7,
      contributing_count: 3,
      missing_unit_ids: ['unit-0', 'unit-1'],
      pending_unit_ids: ['unit-5'],
      missing_settings: [settings],
      baseline,
      response_scale: 'log',
      prediction_block: 'Next 01',
      proposals: [
        { ...proposal, key: 'repeats', shared_settings: 2, efficiency: repair.efficiency },
        repair,
      ],
      remaining_capacity: 1,
      warnings: [],
      ...overrides,
    } satisfies DesignProposalPreview,
    { headers: { ETag: snapshot.etag } }
  );
}

function openFollowUp(read: Reply<DesignProposalPreview>, status: 'planned' | 'active' = 'active') {
  return renderPlanner('preview', read, factors.slice(1), {
    planned,
    study: { ...experiment, status, run_count: 5, planned_unit_count: 6, bound_unit_count: 5 },
    analysis: {
      ...plan,
      equivalence_factors: [
        { id: pressure, name: 'Pressure', levels: ['100000000', '100000000.000000000000000002'] },
      ],
      response_options: [{ ...response, id: pressure, retired: true }, response],
    },
  });
}
function assumptions() {
  field(/Noise/, '0.2');
  field(/Meaningful/, '0.6');
}
function compare() {
  fireEvent.click(screen.getByRole('button', { name: 'Compare designs' }));
}

it('counts planned units including pending runs and accepts a single center within the remaining budget', async () => {
  const { requests } = await openFollowUp(
    () =>
      preview({
        response_scale: null,
        missing_unit_ids: [],
        missing_settings: [],
        contributing_count: 6,
        prediction_block: null,
        proposals: [
          { ...proposal, runs: [{ standard_order: 1, center: true, settings }], efficiency: null },
        ],
        remaining_capacity: 0,
      }),
    'planned'
  );
  expect(screen.getByRole('heading', { name: 'Plan follow-up runs' })).toBeVisible();
  expect(screen.getByText(/6 active planned units .* including archived runs/)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'How many runs?' })).toBeNull();
  assumptions();
  field(/Additions including centers/, '1');
  field(/Center runs/, '2');
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent('Center runs cannot exceed');
  field(/Center runs/, '1');
  field(/Total capacity/, '8');
  field(/Reserve for confirmation/, '2');
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/fit within total capacity/);
  field(/Total capacity/, '10');
  compare();
  expect(await screen.findByText(/1 pending · included in baseline/)).toBeVisible();
  expect(
    screen.getByText(/7 of 10 slots committed .*2 reserved for confirmation .*0 slots left/)
  ).toBeVisible();
  expect(screen.getByText(/Prediction block · No block declared/)).toBeVisible();
  expect(screen.queryByRole('checkbox', { name: /alternative/ })).toBeNull();
  expect(requests).toHaveLength(1);
  expect(requests[0].body).toMatchObject({
    count: 1,
    centers: 1,
    capacity: 10,
    reserve: 2,
    block_label: null,
    response_id: null,
  });
});

it('identifies an unlabeled block as new when every planned unit has a label', async () => {
  await renderPlanner('preview', () => preview(), factors.slice(1), {
    planned: planned.map((row) => ({ ...row, block_label: 'Week 2' })),
    study: {
      ...experiment,
      status: 'active',
      run_count: 5,
      planned_unit_count: 6,
      bound_unit_count: 5,
    },
  });
  expect(screen.getByLabelText('Block for additions')).toHaveDisplayValue('New unlabeled block');
});

it('compares current results with a repair and the returned alternate block, preserving roles and exact values', async () => {
  const { requests, user } = await openFollowUp(() => preview());
  expect(screen.queryByRole('group', { name: 'Planning question' })).toBeNull();
  const block = screen.getByRole('combobox', { name: 'Block for additions' });
  expect(
    within(block)
      .getAllByRole('option')
      .map((option) => option.textContent)
  ).toEqual(['No block declared', '“Week 10”', '“Week 2”', 'New block…']);
  const source = screen.getByRole('combobox', { name: 'Count toward baseline' });
  expect(within(source).getAllByRole('option')).toHaveLength(2);
  assumptions();
  await user.selectOptions(source, 'Current results · Titer (g/L) · natural log scale');
  expect(screen.getByLabelText(/Noise .*natural log/)).toHaveValue(null);
  assumptions();
  await user.selectOptions(block, 'New block…');
  field(/New block label/, 'Week 2');
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/distinct label/);
  expect(requests).toHaveLength(0);
  field(/New block label/, 'Next 01');
  field(/Additions including centers/, '2');
  field(/Center runs/, '1');
  field(/Total capacity/, '12');
  field(/Reserve for confirmation/, '2');
  compare();
  expect(await screen.findByRole('radio', { name: 'Repair' })).toBeChecked();
  expect(requests[0].body).toEqual({
    factors: [
      { factor_id: pressure, low: '100000000', high: '100000000.000000000000000002', step: null },
    ],
    response_id: unit,
    block_label: 'Next 01',
    model: 'main_effects',
    term: [pressure],
    interaction_factor_ids: [],
    count: 2,
    centers: 1,
    capacity: 12,
    reserve: 2,
    noise: 0.2,
    effect: 0.3,
    placement: 'random',
    seed: 1,
  });
  expect(screen.getByText(/Baseline · 3 current values/)).toBeVisible();
  expect(
    screen.getByText(
      /Repair available · 2 missing results .*1 setting without a contributing replicate/
    )
  ).toBeVisible();
  await user.click(screen.getByText(/1 pending · excluded from baseline/));
  const outcomes = within(screen.getByRole('table', { name: 'Missing results and pending units' }));
  expect(outcomes.getByRole('row', { name: /1 01 Missing result/ })).toHaveTextContent('Week 2');
  expect(outcomes.getByRole('row', { name: /2 1 Missing result/ })).toHaveTextContent(
    /Center point/i
  );
  expect(outcomes.getByRole('row', { name: /6 D Pending run/ })).toBeVisible();
  const missing = within(screen.getByRole('table', { name: 'Missing settings' }));
  expect(missing.getByRole('columnheader', { name: /Pressure \(kPa\)/ })).toBeVisible();
  expect(missing.getByText('100000000.000000000000000001')).toBeVisible();
  const additions = within(screen.getByRole('table', { name: 'Ordered settings' })).getAllByRole(
    'row'
  );
  expect(cells(additions[1])).toEqual(['2', '“Next 01”', 'Center', '100000000.000000000000000001']);
  expect(cells(additions[2])).toEqual([
    '1',
    '“Next 01”',
    'Non-center at midpoint',
    '100000000.000000000000000001',
  ]);
  const scores = within(screen.getByRole('table', { name: 'Power and single-run loss' }));
  expect(cells(scores.getByRole('row', { name: /Baseline/ }))).toEqual([
    '32%',
    '—',
    '3 / 3',
    '1',
    'Yes',
    '—',
    '—',
    '—',
  ]);
  expect(cells(scores.getByRole('row', { name: /Repeats/ })).at(-1)).toBe('2');
  await user.click(screen.getByRole('checkbox', { name: 'Compare alternative blocks' }));
  expect(scores.getByRole('row', { name: /Repair · Same block as Week 10/ })).toHaveTextContent(
    '82%'
  );
  await user.click(screen.getByText('Coefficient and mean-response precision'));
  const se = within(screen.getByRole('table', { name: 'Standard errors' }));
  expect(cells(se.getByRole('row', { name: /Baseline/ })).slice(0, 2)).toEqual([
    '1.23',
    'Unavailable',
  ]);
  await user.click(screen.getByText('Efficiency lower bounds'));
  expect(screen.getByText(/4 runs fixed .*baseline and centers/)).toBeVisible();
  await user.selectOptions(block, '“Week 2”');
  expect(screen.queryByRole('region', { name: 'Design comparison' })).toBeNull();
});

it('keeps missing replicates separate from lost settings and shows the repair refusal for a shifted midpoint', async () => {
  const { requests, user } = await openFollowUp(() =>
    preview({
      missing_settings: [],
      prediction_block: 'Week 10',
      proposals: [
        { ...proposal, key: 'foldover', runs: [{ standard_order: 1, settings, center: false }] },
      ],
      warnings: ['Repair requires the original midpoint for each missing center.'],
    })
  );
  field(/Count toward baseline/, unit);
  await user.selectOptions(screen.getByLabelText('Block for additions'), '“Week 10”');
  field(/Additions including centers/, '1');
  assumptions();
  compare();
  expect(
    await screen.findByText(/Repair unavailable · 2 missing results .*0 settings/)
  ).toBeVisible();
  expect(requests[0].body).toMatchObject({
    block_label: 'Week 10',
    count: 1,
    centers: 0,
  });
  expect(screen.getByText(/requires the original midpoint/)).toBeVisible();
  expect(screen.getByRole('radio', { name: 'Mirror foldover' })).toBeChecked();
  expect(screen.getByText('Non-center at midpoint')).toBeVisible();
});

it('withdraws outcome scores on navigation, shows stale results as a refusal, then clears the form on denied access', async () => {
  const { user } = await openFollowUp(
    vi
      .fn()
      .mockReturnValueOnce(
        preview({
          baseline: null,
          contributing_count: 0,
          prediction_block: null,
          proposals: [
            {
              ...proposal,
              metrics: null,
              warnings: ['A pending setting would still have no result.'],
            },
          ],
        })
      )
      .mockReturnValueOnce(
        jsonResponse(
          {
            detail: {
              code: 'invalid_experiment_design',
              message: 'The selected response has stale results. Refresh it before repair.',
            },
          },
          { status: 422 }
        )
      )
      .mockReturnValueOnce(jsonResponse({ detail: { code: 'not_found' } }, { status: 404 }))
  );
  field(/Count toward baseline/, unit);
  assumptions();
  compare();
  expect(await screen.findByText('No contributing units')).toBeVisible();
  expect(screen.getByText(/pending setting would still/)).toBeVisible();
  await user.click(screen.getByRole('tab', { name: 'Factors' }));
  await user.click(screen.getByRole('tab', { name: 'Planner' }));
  expect(screen.queryByRole('radio')).toBeNull();
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/stale results.*Refresh/);
  expect(screen.getByLabelText(/Noise/)).toHaveValue(0.2);
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/experiment design is unavailable/);
  expect(screen.queryByLabelText(/Noise/)).toBeNull();
});

it('keeps compatible inputs while refreshing a follow-up and waits for matching units', async () => {
  const { client, rerender } = await openFollowUp(() => preview());
  field(/Count toward baseline/, unit);
  field(/Additions including centers/, '3');
  assumptions();
  compare();
  await screen.findByRole('radio', { name: 'Repair' });
  const etag = `"experiment:${id}:2"`;
  const key = ['experiment', 'viewer', id, 'design'];
  rerender(
    design({
      ...experiment,
      status: 'active',
      record_revision: '2',
      run_count: 6,
      planned_unit_count: 6,
      bound_unit_count: 6,
    })
  );
  expect(await screen.findByRole('button', { name: 'Refresh design' })).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Design comparison' })).toBeNull();
  expect(screen.getByLabelText(/Noise/)).toHaveValue(0.2);
  const button = screen.getByRole('button', { name: 'Compare designs' });
  expect(button).toBeDisabled();
  client.setQueriesData(
    { queryKey: [...key, 'analysis-plan'] },
    {
      etag,
      data: { ...plan, response_options: [response] },
    }
  );
  client.setQueriesData(
    { queryKey: [...key, 'factors'] },
    {
      etag,
      data: { ...snapshot.data, factors: factors.slice(1), total: 1 },
    }
  );
  await waitFor(() => expect(screen.getByLabelText(/Count toward baseline/)).toHaveValue(unit));
  expect(button).toBeDisabled();
  client.setQueryData([...key, 'unit-selection', null, '2'], {
    etag,
    data: planned.map((row) => ({ ...row, current_run_id: row.current_run_id ?? 'run-5' })),
  });
  await waitFor(() => expect(button).toBeEnabled());
  expect(screen.getByLabelText(/Additions including centers/)).toHaveValue(3);
  expect(screen.getByLabelText(/Noise/)).toHaveValue(0.2);
  expect(screen.getByLabelText(/Meaningful/)).toHaveValue(0.6);
  expect(screen.queryByRole('radio')).toBeNull();
});

it('keeps the inputs on a busy preview and withholds a result on a different scale', async () => {
  await openFollowUp(
    vi
      .fn()
      .mockReturnValueOnce(
        jsonResponse(
          { detail: { code: 'preparation_concurrency_exceeded', scope: 'workspace', limit: 2 } },
          { status: 429 }
        )
      )
      .mockReturnValueOnce(preview({ response_scale: 'raw' }))
  );
  field(/Count toward baseline/, unit);
  assumptions();
  compare();
  expect(await screen.findByRole('alert')).toHaveTextContent(/workspace.*limit of 2/);
  expect(screen.getByLabelText(/Noise/)).toHaveValue(0.2);
  compare();
  expect(await screen.findByRole('button', { name: 'Refresh design' })).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Design comparison' })).toBeNull();
});

it('reviews the requested block even while comparing alternative scores and cancels without writing', async () => {
  scientist();
  const { user, writes } = await openFollowUp(() => preview());
  field(/Count toward baseline/, unit);
  assumptions();
  field(/Block for additions/, 'new');
  field(/New block label/, 'Next 01');
  field(/Additions including centers/, '2');
  field(/Center runs/, '1');
  compare();
  await user.click(await screen.findByRole('checkbox', { name: 'Compare alternative blocks' }));
  await user.click(screen.getByRole('button', { name: 'Review adoption' }));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByRole('heading', { name: /Repair/ })).toBeVisible();
  expect(dialog.getByText(/Block · “Next 01”/)).toBeVisible();
  expect(dialog.getByText(/Titer .*natural log scale/)).toBeVisible();
  expect(dialog.queryByText(/Same block as Week 10/)).toBeNull();
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('dialog')).toBeNull();
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Review adoption' })).toHaveFocus()
  );
  expect(writes).toHaveLength(0);
});
