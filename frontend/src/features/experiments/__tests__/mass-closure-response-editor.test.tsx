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
  base,
  carbonDioxide,
  density,
  feed,
  massInput,
  massMetrics,
  massOptions,
  oxygen,
  scale,
  storedMass,
  storedMassSpec,
  volume,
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

async function setup(responses: ResponseDefinition[] = [], refusal?: Response) {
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
          if (refusal) return refusal;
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

async function weighBroth(user: User) {
  await user.selectOptions(screen.getByLabelText('Volume source'), 'weight_over_density');
  await pick(user, 'Vessel mass', /^Scale/);
}

async function declareDensity(user: User) {
  await user.selectOptions(screen.getByLabelText('Density form'), 'constant');
  await user.type(screen.getByLabelText('Density (g/L)'), '1030');
  await user.type(screen.getByLabelText('Density source'), 'Lab notebook');
}

async function addSolution(user: User, row: number, name: string, metric: RegExp) {
  await user.click(screen.getByRole('button', { name: 'Add solution' }));
  const solution = `Solution ${row}`;
  if (name) await user.type(group(solution).getByLabelText('Name'), name);
  await user.click(group(solution).getByLabelText('Metric'));
  const option = await screen.findByRole('option', { name: metric });
  expect(screen.queryByRole('option', { name: /Glucose feed/ })).not.toBeInTheDocument();
  await user.click(option);
}

afterEach(() => vi.unstubAllGlobals());

it('saves weighed mass with zero tare, declared density, two solutions and gas inputs', async () => {
  const { user, put } = await setup();
  await addMass(user);
  expect(screen.getByLabelText('Objective')).toHaveValue('descriptive');
  expect(screen.queryByLabelText('Range low')).not.toBeInTheDocument();
  await weighBroth(user);
  await user.type(screen.getByLabelText('Tare (g)'), '0');
  await declareDensity(user);
  await addSolution(user, 1, 'Feed', /^Feed mass/);
  await addSolution(user, 2, 'Base', /^Base mass/);
  await pick(user, 'Oxygen uptake', /^Oxygen total/);
  await pick(user, 'Carbon dioxide release', /^Carbon total/);
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith({
    responses: [
      {
        label: 'Mass closure',
        position: 1,
        objective: 'descriptive',
        target_value: null,
        range_low: null,
        range_high: null,
        is_primary: true,
        analysis_scale: 'raw',
        spec: {
          schema_version: 2,
          inputs: {
            vessel_mass: massInput(scale.id),
            oxygen_uptake: massInput(oxygen.id),
            carbon_dioxide_release: massInput(carbonDioxide.id),
          },
          selection: {
            window: { kind: 'all' },
            quality: ['good'],
            missing_policy: 'no_result_with_reason',
          },
          calculation: {
            method: 'mass_closure:v1',
            parameters: {
              max_bracket_gap_hours: 2,
              volume_source: 'weight_over_density',
              tare_g: 0,
              density: { constant: 1030, source: 'Lab notebook' },
            },
          },
          solutions: { Feed: massInput(feed.id), Base: massInput(base.id) },
        },
      },
    ],
  });
});

it('switches to ungassed measured volume and keeps the measured density series', async () => {
  const { user, put } = await setup();
  await addMass(user);
  await weighBroth(user);
  await user.type(screen.getByLabelText('Tare (g)'), '20');
  await user.selectOptions(screen.getByLabelText('Density form'), 'series');
  await pick(user, 'Density', /^Broth density/);
  await user.selectOptions(screen.getByLabelText('Volume source'), 'measured');
  expect(screen.queryByLabelText('Tare (g)')).not.toBeInTheDocument();
  expect(screen.queryByRole('group', { name: 'Vessel mass' })).not.toBeInTheDocument();
  await pick(user, 'Volume', /^Broth volume/);
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith({
    responses: [
      expect.objectContaining({
        spec: {
          schema_version: 2,
          inputs: { volume: massInput(volume.id), density: massInput(density.id) },
          selection: {
            window: { kind: 'all' },
            quality: ['good'],
            missing_policy: 'no_result_with_reason',
          },
          calculation: {
            method: 'mass_closure:v1',
            parameters: {
              max_bracket_gap_hours: 2,
              volume_source: 'measured',
              volume_reading: 'ungassed_volume',
            },
          },
        },
      }),
    ],
  });
});

it('saves a measured density value over its own interval', async () => {
  const { user, put } = await setup();
  await addMass(user);
  await weighBroth(user);
  await user.type(screen.getByLabelText('Tare (g)'), '10');
  await user.selectOptions(screen.getByLabelText('Density form'), 'value');
  await user.type(screen.getByLabelText('Density (g/L)'), '1020.5');
  await user.type(screen.getByLabelText('Density start (hours)'), '0.5');
  await user.type(screen.getByLabelText('Density end (hours)'), '12');
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith({
    responses: [
      expect.objectContaining({
        spec: expect.objectContaining({
          inputs: { vessel_mass: massInput(scale.id) },
          calculation: {
            method: 'mass_closure:v1',
            parameters: {
              max_bracket_gap_hours: 2,
              volume_source: 'weight_over_density',
              tare_g: 10,
              density: {
                g_per_l: 1020.5,
                window: { kind: 'interval', start_hours: 0.5, end_hours: 12 },
              },
            },
          },
        }),
      }),
    ],
  });
});

it.each([
  ['', 'Solution 2: Enter a name.'],
  ['Feed', 'Solution 2: Names must be unique.'],
  ['Base.1', 'Solution 2: Names cannot contain a dot.'],
])('rejects an invalid solution name %j locally', async (name, message) => {
  const { user, put } = await setup();
  await addMass(user);
  await weighBroth(user);
  await user.type(screen.getByLabelText('Tare (g)'), '0');
  await declareDensity(user);
  await addSolution(user, 1, 'Feed', /^Feed mass/);
  await addSolution(user, 2, name, /^Base mass/);
  await user.click(save());
  expect(screen.getByText(`Mass closure: ${message}`)).toBeVisible();
  expect(put).not.toHaveBeenCalled();
});

it('rejects missing density, missing tare and a gas given and declared absent', async () => {
  const { user, put } = await setup();
  await addMass(user);
  await weighBroth(user);
  await pick(user, 'Oxygen uptake', /^Oxygen total/);
  await user.click(screen.getByLabelText('Oxygen absent'));
  await user.click(save());
  expect(screen.getByText(/Choose a density form\./)).toBeVisible();
  expect(screen.getByText(/Enter a finite tare in grams\./)).toBeVisible();
  expect(screen.getByText(/Oxygen uptake is given and declared absent\./)).toBeVisible();
  expect(put).not.toHaveBeenCalled();
});

it('shows stored details and saves a label change without a spec', async () => {
  const { user, put } = await setup([storedMass]);
  await user.click(await screen.findByText('Definition details'));
  expect(screen.getByText('Volume source · Weight over density')).toBeVisible();
  expect(screen.getByText('Tare · 0 g')).toBeVisible();
  expect(screen.getByText('Density · Declared constant · 1030 g/L · Lab notebook')).toBeVisible();
  expect(await screen.findByText('Feed · Feed mass')).toBeVisible();
  expect(screen.getByText('Base · Base mass')).toBeVisible();
  const edit = await screen.findByRole('button', { name: 'Edit response Mass recovery' });
  await waitFor(() => expect(edit).toBeEnabled());
  await user.click(edit);
  expect(group('Solution 1').getByLabelText('Name')).toHaveValue('Feed');
  expect(group('Solution 2').getByLabelText('Name')).toHaveValue('Base');
  await user.clear(screen.getByLabelText('Label'));
  await user.type(screen.getByLabelText('Label'), 'Mass balance');
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith({ responses: [{ id: storedMass.id, label: 'Mass balance' }] });
});

it('preserves the saved gas form when changing the tare', async () => {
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
  const tare = screen.getByLabelText('Tare (g)');
  await user.clear(tare);
  await user.type(tare, '5');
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
            parameters: {
              max_bracket_gap_hours: 2,
              volume_source: 'weight_over_density',
              tare_g: 5,
              density: { constant: 1030, source: 'Lab notebook' },
            },
          },
        }),
      },
    ],
  });
});

it('keeps a stored gassed-level mass closure read-only', async () => {
  await setup([
    storedMass,
    {
      ...storedMass,
      id: ids.secondResponse,
      label: 'Gassed mass recovery',
      active_spec: {
        ...storedMass.active_spec,
        spec: {
          ...storedMassSpec,
          inputs: { volume: massInput(volume.id), density: massInput(density.id) },
          calculation: {
            method: 'mass_closure:v1',
            parameters: {
              max_bracket_gap_hours: 2,
              volume_source: 'measured',
              volume_reading: 'gassed_level',
            },
          },
        },
      },
    },
  ]);
  const editable = await screen.findByRole('button', { name: 'Edit response Mass recovery' });
  await waitFor(() => expect(editable).toBeEnabled());
  expect(screen.getByRole('button', { name: 'Edit response Gassed mass recovery' })).toBeDisabled();
});

it('places server problems in the solution row and under the volume source', async () => {
  const { user } = await setup(
    [],
    jsonResponse(
      {
        detail: {
          code: 'design_validation_failed',
          errors: [
            {
              pointer: '/responses/0/spec/solutions.Feed',
              code: 'balance_role_invalid',
              message: 'needs a mass total',
            },
            {
              pointer: '/responses/0/spec/calculation/parameters/volume_source',
              code: 'end_mass_not_independent',
            },
          ],
        },
      },
      { status: 422 }
    )
  );
  await addMass(user);
  await weighBroth(user);
  await user.type(screen.getByLabelText('Tare (g)'), '0');
  await declareDensity(user);
  await addSolution(user, 1, 'Feed', /^Feed mass/);
  await user.click(save());
  expect(await group('Solution 1').findByRole('alert')).toHaveTextContent(
    'Feed: needs a mass total'
  );
  expect(screen.getByLabelText('Volume source')).toHaveAccessibleDescription(
    /— Volume source: Choose an independent measurement for the final mass\.$/
  );
});

it('previews the mass closure and identifies its solution in role details and repeats', async () => {
  const { user, post } = await setup();
  await addMass(user);
  await weighBroth(user);
  await user.type(screen.getByLabelText('Tare (g)'), '0');
  await declareDensity(user);
  await addSolution(user, 1, 'Feed', /^Feed mass/);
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
        parameters: {
          max_bracket_gap_hours: 2,
          volume_source: 'weight_over_density',
          tare_g: 0,
          density: { constant: 1030, source: 'Lab notebook' },
        },
      },
      solutions: { Feed: massInput(feed.id) },
    }),
  });
});
