import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { responseAuthoring, responseSaveReceipt } from '@/__tests__/fixtures/response';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import { ExperimentResponses } from '../components/experiment-responses';
import { balanceOptions, glucose } from './balance-response-fixtures';
import { ids } from './study-results-fixtures';

vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({ can: () => true, retains: () => true }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'scientist' } },
  }),
}));

afterEach(() => vi.unstubAllGlobals());

it('requests eligible metrics and authors a harvest titer with source-specific tolerance', async () => {
  const experiment = experimentFixture({ id: ids.experiment });
  const metric = {
    ...glucose,
    code: 'titer',
    display_name: 'Titer',
    species: 'product',
    analysis_role: 'product',
  };
  const substrate = {
    ...glucose,
    id: 'aaaaaaaa-1111-4222-8333-444444444447',
    analysis_role: 'substrate',
  };
  const save = vi.fn<(body: unknown) => void>();
  const metricListQuantities: (string | null)[] = [];
  let revision = '1';
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => {
      const { pathname, searchParams } = new URL(input);
      switch (pathname) {
        case '/api/analysis-choices':
          return jsonResponse({ response_authoring: responseAuthoring });
        case '/api/balance-methods':
          return jsonResponse(balanceOptions);
        case '/api/event-kinds':
          return jsonResponse([]);
        case '/api/units':
          return jsonResponse([
            { id: ids.unit, name: 'grams per liter', symbol: 'g/L', unit_type: 'concentration' },
          ]);
        case '/api/metrics': {
          const quantity = searchParams.get('response_quantity');
          metricListQuantities.push(quantity);
          const metrics = quantity === 'harvest_titer' ? [metric] : [substrate, metric];
          return jsonResponse({ metrics, total: metrics.length });
        }
        case '/api/metric-types/selected':
          return jsonResponse({ metrics: [metric], catalogue_epoch: '1' });
        case `/api/experiments/${experiment.id}`:
          return jsonResponse({ ...experiment, record_revision: revision });
        case `/api/experiments/${experiment.id}/responses`:
          if (init?.method === 'PUT') {
            save(JSON.parse(String(init.body)));
            revision = '2';
            return jsonResponse(responseSaveReceipt);
          }
          return jsonResponse(
            { responses: [], total: 0, limit: 20, offset: 0 },
            { headers: { etag: `"experiment:${experiment.id}:${revision}"` } }
          );
        default:
          throw new Error(`Unexpected request to ${pathname}`);
      }
    })
  );
  const user = userEvent.setup();
  await renderAt('/', <ExperimentResponses experiment={experiment} active />, {
    wrapper: testQueryWrapper(),
  });
  await user.click(await screen.findByRole('button', { name: 'Product at harvest' }));
  const draft = within(screen.getByRole('group', { name: 'New response 1' }));
  expect(draft.getByLabelText('Label')).toHaveValue('Product at harvest');
  expect(draft.getByLabelText('Calculation')).toBeDisabled();
  expect(draft.getByLabelText('Event kind')).toBeDisabled();
  expect(draft.getByLabelText('Observation to take')).toBeDisabled();
  const tolerance = draft.getByLabelText('Tolerance (hours, inclusive) · Default');
  expect(tolerance).toBeDisabled();
  expect(tolerance).toHaveValue('6');
  await user.click(draft.getByLabelText('Primary response'));
  await user.click(draft.getByLabelText('Metric'));
  const product = await screen.findByRole('option', { name: /Titer/ });
  expect(metricListQuantities).toContain('harvest_titer');
  expect(screen.queryByRole('option', { name: /Glucose/ })).not.toBeInTheDocument();
  await user.click(product);
  await user.selectOptions(draft.getByLabelText('Source'), 'measurements');
  expect(tolerance).toHaveValue('0.5');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText('Response changes saved.');

  expect(save.mock.calls[0][0]).toMatchObject({
    responses: [
      {
        label: 'Product at harvest',
        quantity: 'harvest_titer',
        spec: {
          input: {
            metric_id: ids.metric,
            source_kind: 'measurements',
            titer_basis: 'concentration',
          },
          selection: { window: { kind: 'event', event: { event_kind: 'final_harvest' } } },
          calculation: {
            method: 'event_value:v1',
            parameters: {
              selection: 'prior',
              tolerance_hours: 0.5,
              tolerance_rule: 'event_value_tolerance_by_source:v1',
            },
          },
        },
      },
    ],
  });
});
