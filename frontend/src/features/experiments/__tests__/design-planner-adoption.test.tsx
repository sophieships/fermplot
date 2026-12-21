import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import type { AdoptedDesign, DesignProposalPreview } from '@/lib/api/endpoints/design-planner';
import type { ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import { experiment, plan } from './analysis-plan-fixtures';
import {
  canRead,
  design,
  factors,
  field,
  pressure,
  proposal,
  renderPlanner,
  scientist,
  session,
  unit,
} from './design-planner-fixtures';
import { id, snapshot } from './experiment-design-fixtures';

const warning = 'Adoption sets numeric coding. The plan uses automatic coding for Pressure.';
const reason = 'Prioritize the pressure contrast.';
const scored = {
  ...proposal,
  key: 'full_factorial',
  metrics: { ...proposal.metrics!, power: null, residual_df: 0 },
  warnings: ['No residual degrees of freedom remain for estimating noise.'],
};
const summary = {
  existing_count: 0,
  contributing_count: 0,
  pending_unit_ids: [],
  missing_unit_ids: [],
  missing_settings: [],
  prediction_block: null,
  response_scale: 'log' as const,
  remaining_capacity: 0,
  baseline: null,
  warnings: [warning],
};
const record: AdoptedDesign = {
  ...summary,
  record_revision: '2',
  created_at: '2026-11-08T16:00:00Z',
  actor: 'Robin',
  actor_principal_id: unit,
  reason,
  request: {
    factors: [
      { factor_id: id, low: '1', high: '2' },
      { factor_id: pressure, low: '100000000', high: '100000000.000000000000000002' },
    ],
    term: [pressure],
    response_id: unit,
    capacity: 4,
    count: 2,
    reserve: 2,
    noise: 2,
    effect: 3,
    seed: 1,
  },
  proposal: scored,
  preview_digest: 'b'.repeat(64),
  added_unit_ids: ['unit-a', 'unit-b'],
  prior_revision_id: 'old-plan',
  revision_id: 'new-plan',
  prior_captures: { [unit]: 'capture-1' },
  factor_labels: { [id]: 'Original temperature', [pressure]: 'Original pressure (kPa)' },
  response_labels: { [unit]: 'Original yield' },
  response_unit_symbol: 'g/L',
};

function receipt() {
  return jsonResponse({
    receipt_id: unit,
    operation: 'experiment.design.apply',
    idempotency_key: 'saved',
    status_code: 200,
    committed_at: record.created_at,
    result: { kind: 'experiment', id, record_revision: '2', context_revision: '2' },
  } satisfies ExperimentReceipt);
}
function refusal(status: number, code: string) {
  return jsonResponse({ detail: { code } }, { status });
}
function compare() {
  fireEvent.click(screen.getByRole('button', { name: 'Compare designs' }));
}
async function open(
  apply: () => Response | Promise<Response> = receipt,
  proposals = [proposal, scored]
) {
  scientist();
  let epoch = 0;
  const view = await renderPlanner(
    'preview',
    () =>
      jsonResponse(
        {
          ...summary,
          proposals,
          digest: (++epoch === 1 ? 'b' : 'c').repeat(64),
        } satisfies DesignProposalPreview,
        { headers: { ETag: 'W/' + snapshot.etag } }
      ),
    factors,
    {
      apply,
      analysis: {
        ...plan,
        response_options: [
          { id: unit, label: 'Original yield', scale: 'log', unit_symbol: 'g/L', retired: false },
        ],
      },
      history: () => jsonResponse({ designs: [record], offset: 0, limit: 5, total: 1 }),
    }
  );
  field(/Temperature Low/, '1');
  field(/Temperature High/, '2');
  field(/Pressure Low/, '100000000');
  field(/Pressure High/, '100000000.000000000000000002');
  field(/Noise/, '2');
  field(/Meaningful/, '6');
  field(/Reserve for confirmation/, '2');
  compare();
  await screen.findByRole('radio', { name: 'Targeted search' });
  return view;
}
async function review() {
  fireEvent.click(await screen.findByRole('button', { name: 'Review adoption' }));
  return within(await screen.findByRole('dialog'));
}
async function send() {
  const dialog = await review();
  field(/Reason for adoption/, reason);
  fireEvent.click(dialog.getByRole('button', { name: 'Adopt design' }));
}

it('reviews and adopts only the selected saturated sheet, then refreshes the experiment and opens history', async () => {
  const pending = Promise.withResolvers<Response>();
  const { client, requests, writes, user } = await open(() => pending.promise);
  await user.click(screen.getByRole('radio', { name: 'Full factorial' }));
  const dialog = await review();
  expect(dialog.getByRole('heading', { name: /Full factorial/ })).toBeVisible();
  expect(dialog.getByText(warning)).toBeVisible();
  expect(dialog.getByText(/low-to-high change 6/)).toBeVisible();
  expect(
    dialog.getByText(/Original yield \(g\/L\) · natural log scale · residual SD 2/)
  ).toBeVisible();
  expect(dialog.getByText(/Saturated design/)).toBeVisible();
  expect(
    dialog.getByText(/preserves prior Effects.*without creating units or predictions/)
  ).toBeVisible();
  expect(dialog.getByText('100000000.000000000000000002')).toBeVisible();
  const save = dialog.getByRole('button', { name: 'Adopt design' });
  field(/Reason for adoption/, '   ');
  expect(save).toBeDisabled();
  field(/Reason for adoption/, 'a'.repeat(1001));
  expect(dialog.getByRole('alert')).toHaveTextContent('1,000');
  expect(save).toBeDisabled();
  field(/Reason for adoption/, '  ' + reason + '  ');
  const key = ['experiment', 'scientist', id, 'activity'];
  client.setQueryData(key, { items: [] });
  expect(writes).toHaveLength(0);
  fireEvent.click(save);
  fireEvent.click(save);
  await waitFor(() => expect(writes).toHaveLength(1));
  const headers = new Headers(writes[0].headers);
  expect(headers.get('If-Match')).toBe(snapshot.etag);
  expect(headers.get('Idempotency-Key')).toBeTruthy();
  expect(JSON.parse(String(requests[0].body))).toMatchObject({ response_id: unit, effect: 3 });
  expect(JSON.parse(String(writes[0].body))).toEqual({
    request: JSON.parse(String(requests[0].body)),
    key: 'full_factorial',
    digest: 'b'.repeat(64),
    reason,
  });
  await act(async () => pending.resolve(receipt()));
  expect(await screen.findByText(/Design adopted · Experiment revision 2/)).toBeVisible();
  expect(await screen.findByText(reason)).toBeVisible();
  expect(client.getQueryState(key)?.isInvalidated).toBe(true);
  expect(screen.queryByRole('radio')).toBeNull();
});

it('declines unscored and rank-deficient sheets regardless of alternative block scores', async () => {
  const { user, writes } = await open(receipt, [
    { ...proposal, metrics: null, alternative_phase: proposal.metrics },
    {
      ...proposal,
      key: 'repair',
      metrics: { ...proposal.metrics!, rank: 2 },
      alternative_phase: proposal.metrics,
    },
  ]);
  for (const name of ['Repair', 'Targeted search']) {
    await user.click(screen.getByRole('radio', { name }));
    expect(screen.getByText(/requires a scored design with full rank/)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Review adoption' })).toBeNull();
  }
  expect(writes).toHaveLength(0);
});

it.each([
  [409, 'inputs_changed'],
  [412, 'precondition_failed'],
] as const)('requires a fresh comparison after %i', async (status, code) => {
  const { writes } = await open(
    vi.fn().mockReturnValueOnce(refusal(status, code)).mockImplementation(receipt)
  );
  await send();
  expect(await screen.findByRole('alert')).toHaveTextContent(/Compare designs again/);
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByRole('radio')).toBeNull();
  const button = screen.getByRole('button', { name: 'Compare designs' });
  await waitFor(() => expect(button).toBeEnabled());
  compare();
  await send();
  await screen.findByText(/Design adopted/);
  expect(JSON.parse(String(writes[1].body)).digest).toBe('c'.repeat(64));
  expect(new Headers(writes[1].headers).get('Idempotency-Key')).not.toBe(
    new Headers(writes[0].headers).get('Idempotency-Key')
  );
});

it('keeps one immutable command across busy, uncertain, dismissal and later experiment changes', async () => {
  const { writes, user, rerender } = await open(
    vi
      .fn()
      .mockReturnValueOnce(refusal(409, 'command_busy'))
      .mockRejectedValueOnce(new TypeError('Lost reply'))
      .mockImplementation(receipt)
  );
  await send();
  expect(await screen.findByRole('alert')).toHaveTextContent(/Another command/);
  expect(screen.getByLabelText(/Reason for adoption/)).toHaveAttribute('readonly');
  const retry = () => screen.getByRole('button', { name: 'Retry adoption' });
  await waitFor(() => expect(retry()).toBeEnabled());
  await user.click(retry());
  expect(await screen.findByRole('alert')).toHaveTextContent(/could not be confirmed/);
  await user.click(screen.getByRole('button', { name: 'Close and recover later' }));
  expect(screen.queryByRole('button', { name: 'Review adoption' })).toBeNull();
  expect(screen.getByText(/Recover adoption.*before reviewing/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Compare designs' })).toHaveAccessibleDescription(
    /Recover adoption/
  );
  rerender(design({ ...experiment, record_revision: '2' }));
  await user.click(screen.getByRole('button', { name: 'Recover adoption' }));
  expect(screen.getByLabelText(/Reason for adoption/)).toHaveValue(reason);
  await user.click(retry());
  await screen.findByText(/Design adopted/);
  expect(writes).toHaveLength(3);
  for (const write of writes.slice(1)) {
    expect(write.body).toBe(writes[0].body);
    for (const header of ['If-Match', 'Idempotency-Key']) {
      expect(new Headers(write.headers).get(header)).toBe(
        new Headers(writes[0].headers).get(header)
      );
    }
  }
});

it.each(['scope', 'role', 'revision', 'context', 'capability'])(
  'withdraws the open review on a %s change',
  async (change) => {
    const { writes, rerender } = await open();
    await review();
    field(/Reason for adoption/, reason);
    if (change === 'scope') session.mockReturnValue({ scopeKey: 'other', role: 'scientist' });
    if (change === 'role') session.mockReturnValue({ scopeKey: 'scientist', role: 'viewer' });
    if (change === 'capability') canRead.mockImplementation((op) => op === 'experiments.read');
    rerender(
      design({
        ...experiment,
        record_revision: change === 'revision' ? '2' : '1',
        context_revision: change === 'context' ? '2' : '1',
      })
    );
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Review adoption' })).toBeNull();
    expect(writes).toHaveLength(0);
  }
);

it('reads paged history without a preview using only original labels, exact settings and prior capture links', async () => {
  const history = vi.fn((url: URL) => {
    const offset = Number(url.searchParams.get('offset'));
    const entry = offset ? { ...record, reason: 'Earlier choice', record_revision: '1' } : record;
    return jsonResponse({ designs: [entry], total: 6, offset, limit: 5 });
  });
  const { user, requests } = await renderPlanner('preview', receipt, factors, { history });
  await user.click(screen.getByRole('button', { name: 'Adoption history' }));
  await user.click(await screen.findByRole('button', { name: /View decision for revision 2/ }));
  const region = within(screen.getByRole('region', { name: 'Adoption history' }));
  expect(region.getByText(/Robin/)).toHaveTextContent(/8 Nov 2026/);
  expect(region.getByText(reason)).toBeVisible();
  expect(
    region.getByText(/Original yield \(g\/L\) · natural log scale · residual SD 2/)
  ).toBeVisible();
  expect(region.getByText(/low-to-high change 6/)).toBeVisible();
  expect(region.getByText('old-plan')).toBeVisible();
  expect(region.getByText('new-plan')).toBeVisible();
  expect(
    region.getByRole('link', { name: 'Original yield Effects before adoption' })
  ).toHaveAttribute('href', expect.stringContaining('effectsCapture=capture-1'));
  const sheet = within(region.getByRole('table', { name: 'Adopted settings' }));
  expect(sheet.getByRole('columnheader', { name: /Original pressure \(kPa\)/ })).toBeVisible();
  expect(sheet.getByText('100000000.000000000000000002')).toBeVisible();
  expect(sheet.getByRole('row', { name: /unit-a/ })).toHaveTextContent(
    '100000000.000000000000000002'
  );
  await user.click(region.getByRole('button', { name: 'Next' }));
  expect(await region.findByText('Earlier choice')).toBeVisible();
  expect(history.mock.calls.map(([url]) => Object.fromEntries(url.searchParams))).toEqual([
    { limit: '5', offset: '0' },
    { limit: '5', offset: '5' },
  ]);
  expect(requests).toHaveLength(0);
});

it('withdraws the planner and history on an access refusal', async () => {
  const { user } = await renderPlanner('preview', receipt, factors, {
    history: () => refusal(404, 'not_found'),
  });
  await user.click(screen.getByRole('button', { name: 'Adoption history' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(/design is unavailable/);
  await waitFor(() => expect(screen.queryByRole('region', { name: 'Run planner' })).toBeNull());
});

it('preserves the reason on a declined plan change and discards it when editing the comparison', async () => {
  const { user, writes } = await open(() =>
    jsonResponse(
      {
        detail: {
          code: 'analysis_plan_equivalence_target_invalid',
          message: 'The contrast requires exactly two levels.',
        },
      },
      { status: 422 }
    )
  );
  await send();
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The contrast requires exactly two levels.'
  );
  const input = screen.getByLabelText(/Reason for adoption/);
  expect(input).toHaveValue('Prioritize the pressure contrast.');
  expect(input).not.toHaveAttribute('readonly');
  const cancel = screen.getByRole('button', { name: 'Cancel' });
  await waitFor(() => expect(cancel).toBeEnabled());
  await user.click(cancel);
  field(/Noise/, '5');
  expect(screen.queryByRole('button', { name: 'Review adoption' })).toBeNull();
  compare();
  await review();
  expect(screen.getByLabelText(/Reason for adoption/)).toHaveValue('');
  expect(writes).toHaveLength(1);
});

it('removes the review and cached decisions after the server refuses access to a write', async () => {
  const { user, writes } = await open(() => refusal(403, 'workspace_permission_denied'));
  await user.click(screen.getByRole('button', { name: 'Adoption history' }));
  await screen.findByText(reason);
  await send();
  expect(await screen.findByRole('alert')).toHaveTextContent(/design is unavailable/);
  expect(screen.queryByText(reason)).toBeNull();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(writes).toHaveLength(1);
});
