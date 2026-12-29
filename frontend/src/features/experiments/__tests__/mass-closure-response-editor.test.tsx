import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { responseSaveReceipt } from '@/__tests__/fixtures/response';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import { ExperimentResponses } from '../components/experiment-responses';
import { storedClosureSpec } from './closure-response-fixtures';
import {
  massInput,
  massMetrics,
  massOptions,
  oxygen,
  storedMass,
  storedMassSpec,
} from './mass-closure-response-fixtures';
import { experiment, ids } from './study-results-fixtures';

vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({ can: () => true, retains: () => true }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'scientist' } },
  }),
}));

const responsesUrl = `/api/experiments/${experiment.id}/responses`;
type User = ReturnType<typeof userEvent.setup>;
const save = () => screen.getByRole('button', { name: 'Save changes' });
const group = (name: string) => within(screen.getByRole('group', { name }));

async function setup(responses: ResponseDefinition[] = []) {
  let revision = '1';
  const put = vi.fn<(body: unknown) => void>();
  const post = vi.fn<(body: unknown) => void>();
  vi.stubGlobal('fetch', async (request: string, init?: RequestInit) => {
    const { pathname, searchParams } = new URL(request);
    switch (pathname) {
      case '/api/balance-methods':
        return jsonResponse(massOptions);
      case '/api/units':
        return jsonResponse([]);
      case '/api/metric-types/selected':
        return jsonResponse({
          catalogue_epoch: '1',
          metrics: massMetrics.filter(({ id }) => searchParams.getAll('ids').includes(id)),
        });
      case '/api/metrics': {
        const rows = massMetrics.filter(
          ({ quantity_kind, species }) =>
            quantity_kind === searchParams.get('quantity_kind') &&
            (!searchParams.has('species') || species === searchParams.get('species'))
        );
        return jsonResponse({ metrics: rows, total: rows.length });
      }
      case `/api/experiments/${experiment.id}`:
        return jsonResponse({ ...experiment, record_revision: revision });
      case responsesUrl:
        if (init?.method === 'PUT') {
          put(JSON.parse(String(init.body)));
          revision = '2';
          return jsonResponse(responseSaveReceipt);
        }
        return jsonResponse(
          { responses, total: responses.length, limit: 20, offset: 0 },
          { headers: { etag: `"experiment:${experiment.id}:${revision}"` } }
        );
      case `/api/experiments/${experiment.id}/response-input-runs`:
        return jsonResponse({
          runs: [{ id: ids.run, name: 'Fermenter A', status: 'completed', membership: 'home' }],
          total: 1,
          offset: 0,
          limit: 50,
        });
      case `${responsesUrl}/preview`:
        post(JSON.parse(String(init?.body)));
        return jsonResponse({
          kind: 'balance_response_preview',
          committed: false,
          snapshot: { run_id: ids.run },
          sources: [],
          result: {
            method: 'mass_closure:v1',
            outcome: 'ambiguous',
            value: null,
            reason: 'run_fact_acquisition_ambiguous',
            role: 'solutions.Feed',
            time_hours: 2,
            bounds: null,
            actual_start_hours: null,
            actual_end_hours: null,
            fit: null,
            interval_withheld: null,
            repeat_disagreements: { 'solutions.Feed': [{}] },
          },
        });
      default:
        throw new Error(`Unexpected request to ${pathname}`);
    }
  });
  await renderAt('/', <ExperimentResponses experiment={experiment} active />, {
    wrapper: testQueryWrapper(),
  });
  return { user: userEvent.setup(), put, post };
}

async function pick(user: User, name: string, metric: RegExp) {
  await user.click(group(name).getByLabelText('Metric'));
  await user.click(await screen.findByRole('option', { name: metric }));
}

async function addMass(user: User) {
  await user.click(await screen.findByRole('button', { name: 'Add response' }));
  await screen.findByRole('option', { name: 'Mass closure' });
  await user.selectOptions(screen.getByLabelText('Calculation'), 'mass_closure:v1');
  await user.type(screen.getByLabelText('Label'), 'Mass closure');
  await user.type(screen.getByLabelText('Maximum bracket gap (hours)'), '2');
  await user.click(screen.getByLabelText('Primary response'));
}

afterEach(() => vi.unstubAllGlobals());

it('saves a mass closure with no authored vessel inputs', async () => {
  const { user, put } = await setup();
  await addMass(user);
  await user.click(screen.getByLabelText('Carbon dioxide absent'));
  await pick(user, 'Oxygen uptake', /^Oxygen total/);
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith({
    responses: [
      expect.objectContaining({
        label: 'Mass closure',
        spec: {
          ...storedMassSpec,
          inputs: { oxygen_uptake: massInput(oxygen.id) },
          absent_gases: ['carbon_dioxide'],
        },
      }),
    ],
  });
});

it('rejects a gas given and declared absent', async () => {
  const { user, put } = await setup();
  await addMass(user);
  await pick(user, 'Oxygen uptake', /^Oxygen total/);
  await user.click(screen.getByLabelText('Oxygen absent'));
  await user.click(save());
  expect(screen.getByText(/Oxygen uptake is given and declared absent\./)).toBeVisible();
  expect(put).not.toHaveBeenCalled();
});

it('saves a label change without a spec', async () => {
  const { user, put } = await setup([storedMass]);
  const edit = await screen.findByRole('button', { name: 'Edit response Mass recovery' });
  await waitFor(() => expect(edit).toBeEnabled());
  await user.click(edit);
  await user.clear(screen.getByLabelText('Label'));
  await user.type(screen.getByLabelText('Label'), 'Mass balance');
  await user.click(screen.getByRole('radio', { name: 'Correction' }));
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith({
    responses: [{ id: storedMass.id, label: 'Mass balance' }],
    change_reason: 'correction',
  });
});

it('preserves the saved gas form when changing the bracket gap', async () => {
  const gas = storedClosureSpec.gas;
  const { user, put } = await setup([
    {
      ...storedMass,
      active_spec: { ...storedMass.active_spec, spec: { ...storedMassSpec, gas } },
    },
  ]);
  const edit = await screen.findByRole('button', { name: 'Edit response Mass recovery' });
  await waitFor(() => expect(edit).toBeEnabled());
  await user.click(edit);
  const gap = screen.getByLabelText('Maximum bracket gap (hours)');
  await user.clear(gap);
  await user.type(gap, '5');
  await user.click(screen.getByRole('radio', { name: 'Protocol update' }));
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith({
    responses: [
      {
        id: storedMass.id,
        spec: expect.objectContaining({
          gas: {
            form: 'totals',
            carbon_dioxide_release: {
              sign: 'reversed',
              total: massInput('aaaaaaaa-1111-4222-8333-444444444450'),
            },
            oxygen_uptake: {
              sign: 'as_named',
              total: massInput('aaaaaaaa-1111-4222-8333-444444444451'),
            },
          },
          calculation: {
            method: 'mass_closure:v1',
            parameters: { max_bracket_gap_hours: 5 },
          },
        }),
      },
    ],
    change_reason: 'protocol_update',
  });
});

it('previews the mass closure and identifies its solution in role details and repeats', async () => {
  const { user, post } = await setup();
  await addMass(user);
  const preview = within(screen.getByRole('region', { name: 'Preview on a run' }));
  await user.selectOptions(
    preview.getByLabelText('Run'),
    await preview.findByRole('option', { name: /Fermenter A/ })
  );
  await user.click(preview.getByRole('button', { name: 'Preview on this run' }));
  const panel = await screen.findByRole('region', { name: 'Preview result' });
  expect(panel).toHaveTextContent('Multiple acquisitions for Feed at 2 h');
  expect(panel).toHaveTextContent('Feed1 repeat disagreement');
  expect(post).toHaveBeenCalledWith({
    run_id: ids.run,
    spec: expect.objectContaining({
      calculation: {
        method: 'mass_closure:v1',
        parameters: { max_bracket_gap_hours: 2 },
      },
    }),
  });
});
