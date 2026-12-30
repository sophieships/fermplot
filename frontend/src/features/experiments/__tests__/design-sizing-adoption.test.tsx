import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { SizingRecord } from '@/lib/api/endpoints/design-planner';
import { experiment } from './analysis-plan-fixtures';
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
import { detect, reference, requestedInputs, response, submit } from './design-sizing-fixtures';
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
  expect(writes[0].body).toEqual({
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
  expect(writes[1].body).toEqual(writes[0].body);
  const headers = writes[0].headers;
  expect(headers.get('If-Match')).toBe(snapshot.etag);
  expect(headers.get('Idempotency-Key')).toBeTruthy();
  expect(writes[1].headers.get('Idempotency-Key')).toBe(headers.get('Idempotency-Key'));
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
    history: () => ({ designs: [record], total: 1, limit: 5, offset: 0 }),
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
