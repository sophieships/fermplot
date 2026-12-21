import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import type { SizingRecord } from '@/lib/api/endpoints/design-planner';
import { experiment, plan } from './analysis-plan-fixtures';
import {
  cells,
  design,
  factors,
  field,
  pressure,
  receipt,
  renderPlanner,
  scientist,
  unit,
} from './design-planner-fixtures';
import {
  detect,
  found,
  openSizing,
  reference,
  requestedInputs,
  response,
  submit,
} from './design-sizing-fixtures';
import { id, snapshot } from './experiment-design-fixtures';

const reason = 'Allow for a lost observation.';

async function review(title: string) {
  const section = await screen.findByRole('region', { name: title });
  fireEvent.click(within(section).getByRole('button', { name: /Review adoption/ }));
  return screen.findByRole('dialog');
}

it('recovers only the reviewed loss-protected allocation after a lost receipt', async () => {
  scientist();
  const pending = Promise.withResolvers<Response>();
  const apply = vi.fn().mockReturnValueOnce(pending.promise).mockImplementation(receipt);
  const { user, requests, writes, rerender } = await renderPlanner(
    'sizing',
    () =>
      response({
        ...reference,
        warnings: ['Adoption sets numeric coding.'],
      }),
    factors,
    { apply }
  );
  detect();
  submit();
  const dialog = await review('Any one run missing');
  expect(dialog).toHaveTextContent(/Full factorial · Any one run missing/);
  expect(dialog).toHaveTextContent('13 planned units');
  expect(dialog).toHaveTextContent(
    'Assumed response · raw scale · Temperature · detect a change of 2'
  );
  expect(dialog).toHaveTextContent('Adoption sets numeric coding.');
  expect(dialog).toHaveTextContent(/One contrast.*prediction limits.*optimum/);
  expect(dialog).toHaveTextContent('Catalog limit 128 runs · Full factorial');
  await user.click(within(dialog).getByText('Run count search'));
  expect(within(dialog).getByText('13 · Met all requirements')).toBeVisible();
  const sheet = within(dialog).getByRole('table', { name: 'Settings to adopt' });
  expect(cells(within(sheet).getAllByRole('row')[1])).toEqual(['9', 'Non-center', '-1', '-1']);
  field(/Reason for adoption/, reason);
  const save = within(dialog).getByRole('button', { name: 'Adopt design' });
  fireEvent.click(save);
  fireEvent.click(save);
  await waitFor(() => expect(writes).toHaveLength(1));
  expect(JSON.parse(String(writes[0].body))).toEqual({
    request: requestedInputs(requests),
    policy: 'any_one_loss',
    digest: '13'.padStart(64, '0'),
    reason,
  });
  await act(async () => pending.reject(new TypeError('Lost reply')));
  await user.click(await screen.findByRole('button', { name: 'Close and recover later' }));
  expect(screen.getByRole('button', { name: 'Find run counts' })).toBeDisabled();
  expect(screen.queryByRole('button', { name: /Review adoption/ })).toBeNull();
  rerender(design({ ...experiment, record_revision: '2' }));
  await user.click(screen.getByRole('button', { name: 'Recover adoption' }));
  expect(screen.getByRole('dialog')).toHaveTextContent('Any one run missing');
  await user.click(screen.getByRole('button', { name: 'Retry adoption' }));
  await screen.findByText(/Design adopted/);
  expect(writes).toHaveLength(2);
  expect(writes[1].body).toBe(writes[0].body);
  const headers = new Headers(writes[0].headers);
  expect(headers.get('If-Match')).toBe(snapshot.etag);
  expect(headers.get('Idempotency-Key')).toBeTruthy();
  expect(new Headers(writes[1].headers).get('Idempotency-Key')).toBe(
    headers.get('Idempotency-Key')
  );
});

it('reviews a named precision target and invalidates both policies after a stale write', async () => {
  scientist();
  const titer = {
    id: unit,
    label: 'Titer',
    unit_symbol: 'g/L',
    scale: 'log' as const,
    retired: false,
  };
  const { requests, writes } = await renderPlanner(
    'sizing',
    () =>
      response({
        ...reference,
        inputs: requestedInputs(requests),
        response_label: 'Titer',
        response_unit_symbol: 'g/L',
        intact: found(
          Array.from({ length: 25 }, (_, index) => index + 1),
          [
            {
              probability: 0.9122168308,
              worst_loss_probability: 0.8699945469,
              standard_error: 0.40089,
              worst_loss_standard_error: 0.407,
            },
          ]
        ),
        any_one_loss: {
          first_found: null,
          digest: null,
          ranges: [{ first: 25, last: 25, status: 'below_target' }],
        },
      }),
    factors,
    {
      analysis: { ...plan, response_options: [titer] },
      apply: () => jsonResponse({ detail: { code: 'inputs_changed' } }, { status: 409 }),
    }
  );
  openSizing();
  field(/Goal/, 'precision');
  field(/Target probability/, '90');
  field(/half-width/, '1');
  field(/Residual SD 1/, '1');
  field(/Total capacity/, '29');
  submit();
  await screen.findByRole('region', { name: 'Run counts' });
  expect(screen.getAllByRole('button', { name: /Review adoption/ })).toHaveLength(1);
  const dialog = await review('All runs intact');
  expect(dialog).toHaveTextContent(
    'Titer (g/L) · natural log scale · Temperature · 95% CI half-width ≤ 1'
  );
  expect(dialog).toHaveTextContent('Target 90%');
  expect(within(dialog).getByRole('columnheader', { name: 'Intact probability' })).toBeVisible();
  expect(dialog).toHaveTextContent('91.22%');
  field(/Reason for adoption/, 'Meet the interval width target.');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Adopt design' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(/Find run counts again/);
  expect(JSON.parse(String(writes[0].body))).toMatchObject({
    policy: 'intact',
    digest: '25'.padStart(64, '0'),
    request: {
      response_id: unit,
      analysis_scale: 'log',
      goal: { kind: 'precision', half_width: 1 },
    },
  });
  expect(screen.queryByRole('region', { name: 'Run counts' })).toBeNull();
});

it('reads original signed equivalence and pilot assumptions from the saved decision', async () => {
  const record: SizingRecord = {
    ...reference,
    record_revision: '2',
    created_at: '2026-11-08T16:00:00Z',
    actor: 'Robin',
    actor_principal_id: unit,
    reason,
    request: {
      ...reference.inputs,
      response_id: unit,
      analysis_scale: 'log',
      noise: [],
      goal: { kind: 'equivalence', margin: 2, true_difference: -0.25 },
      pilot: { assumption: 'independent_transferable_gaussian', sd: 0.5, df: 6, confidence: 0.8 },
    },
    scenarios: [
      { source: 'pilot', sd: 0.5 },
      { source: 'pilot_upper', sd: 0.699 },
    ],
    policy: 'any_one_loss',
    proposal: {
      ...reference.any_one_loss.first_found!,
      metrics: [
        {
          probability: 0.99,
          worst_loss_probability: 0.98,
          standard_error: 0.28,
          worst_loss_standard_error: 0.29,
        },
        {
          probability: 0.94,
          worst_loss_probability: 0.91,
          standard_error: 0.39,
          worst_loss_standard_error: 0.41,
        },
      ],
    },
    ranges: [
      { first: 5, last: 10, status: 'below_target' },
      { first: 11, last: 12, status: 'unresolved' },
      ...reference.any_one_loss.ranges,
    ],
    added_unit_ids: Array.from({ length: 13 }, (_, index) => 'unit-' + index),
    preview_digest: 'f'.repeat(64),
    prior_revision_id: 'old-plan',
    revision_id: 'new-plan',
    prior_captures: {},
    factor_labels: { [id]: 'Original temperature', [pressure]: 'Pressure' },
    response_labels: { [unit]: 'Original yield' },
    response_unit_symbol: 'g/L',
  };
  const { user, requests } = await renderPlanner('sizing', () => response(), factors, {
    history: () => jsonResponse({ designs: [record], total: 1, limit: 5, offset: 0 }),
  });
  await user.click(screen.getByRole('button', { name: 'Adoption history' }));
  await user.click(await screen.findByRole('button', { name: /View decision/ }));
  const history = screen.getByRole('region', { name: 'Adoption history' });
  expect(history).toHaveTextContent(
    'Original yield (g/L) · natural log scale · Original temperature · 90% CI inside ±2 · true difference -0.25'
  );
  expect(history).toHaveTextContent(
    /Independent Gaussian pilot · SD 0.5 · 6 residual df · 80% one-sided/
  );
  expect(history).toHaveTextContent(/Sizing v1/);
  expect(history).toHaveTextContent('Catalog limit 128 runs · Full factorial');
  expect(within(history).getByText(/11–12 · Numerically unresolved/)).toBeVisible();
  expect(within(history).getByText(/5–10 · No listed layout met/)).toBeVisible();
  expect(within(history).getByRole('row', { name: /Pilot upper limit/ })).toHaveTextContent('91%');
  expect(within(history).getByRole('table', { name: 'Adopted settings' })).toHaveTextContent(
    'unit-12'
  );
  expect(requests).toHaveLength(0);
});

it('withdraws an unsubmitted sizing review when the experiment changes', async () => {
  scientist();
  const { rerender, writes } = await renderPlanner('sizing', () => response());
  detect();
  submit();
  await review('All runs intact');
  rerender(design({ ...experiment, context_revision: '2' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByRole('button', { name: /Review adoption/ })).toBeNull();
  expect(writes).toHaveLength(0);
});

it('requires a refresh if the sizing answer used a different response', async () => {
  scientist();
  const { writes } = await renderPlanner('sizing', () =>
    response({
      ...reference,
      inputs: { ...reference.inputs, response_id: unit },
      response_label: 'Yield',
      response_unit_symbol: '%',
    })
  );
  detect();
  submit();
  expect(await screen.findByRole('button', { name: 'Refresh design' })).toBeVisible();
  expect(screen.queryByRole('button', { name: /Review adoption/ })).toBeNull();
  expect(writes).toHaveLength(0);
});
