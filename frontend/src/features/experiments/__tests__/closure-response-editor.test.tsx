import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { responseSaveReceipt } from '@/__tests__/fixtures/response';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import type { Species } from '@/lib/api/endpoints/species';
import { ExperimentResponses } from '../components/experiment-responses';
import { delivered, glucose, opticalDensity } from './balance-response-fixtures';
import {
  carbonRemoved,
  closureMetrics,
  closureOptions,
  storedClosure,
} from './closure-response-fixtures';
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
const etag = `"experiment:${experiment.id}:1"`;
type User = ReturnType<typeof userEvent.setup>;
const entry = (name: string) => within(screen.getByRole('group', { name }));
const save = () => screen.getByRole('button', { name: 'Save changes' });
const addEntry = () => screen.getByRole('button', { name: 'Add species entry' });
const measuredInput = (metricId: string) => ({
  metric_id: metricId,
  source_kind: 'measurements',
  acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
  assay_method: null,
});
const glucoseAssay = { ...measuredInput(glucose.id), source_kind: 'assay_results' };

const species: Pick<Species, 'code' | 'name' | 'formula'>[] = [
  { code: 'glucose', name: 'Glucose', formula: 'C6H12O6' },
  { code: 'biomass', name: 'Biomass', formula: 'CH1.8O0.5N0.2' },
  { code: 'carbon_dioxide', name: 'Carbon dioxide', formula: 'CO2' },
  { code: 'unknown_material', name: 'Unknown material', formula: null },
];

async function setup(
  responses: ResponseDefinition[] = [],
  refusal?: Response,
  catalogue: typeof species = species,
  cohortHasGasSources = false
) {
  let revision = '1';
  const put = vi.fn<(body: unknown, tag: string | null) => void>();
  const post = vi.fn<(body: unknown) => void>();
  vi.stubGlobal('fetch', async (request: string, init?: RequestInit) => {
    const { pathname, searchParams } = new URL(request);
    switch (pathname) {
      case '/api/balance-methods':
        return jsonResponse(closureOptions);
      case '/api/units':
        return jsonResponse([]);
      case '/api/species': {
        const rows = catalogue.filter(({ code }) => code === searchParams.get('name'));
        return jsonResponse({ species: rows, total: rows.length, limit: 50, offset: 0 });
      }
      case '/api/metric-types/selected':
        return jsonResponse({
          catalogue_epoch: '1',
          metrics: closureMetrics.filter(({ id }) => searchParams.getAll('ids').includes(id)),
        });
      case '/api/metrics': {
        const rows = closureMetrics.filter(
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
          put(JSON.parse(String(init.body)), new Headers(init.headers).get('If-Match'));
          if (refusal) return refusal;
          revision = '2';
          return jsonResponse(responseSaveReceipt);
        }
        return jsonResponse(
          {
            responses,
            cohort_has_gas_sources: cohortHasGasSources,
            total: responses.length,
            limit: 20,
            offset: 0,
          },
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
            method: 'closure:v1',
            outcome: 'ambiguous',
            value: null,
            reason: 'run_fact_acquisition_ambiguous',
            role: 'species.0.concentration',
            time_hours: 2,
            bounds: null,
            actual_start_hours: null,
            actual_end_hours: null,
            fit: null,
            interval_withheld: null,
            repeat_disagreements: {
              'species.0.concentration': [{}],
              'species.1.concentration': [{}],
            },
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

async function addClosure(user: User) {
  await user.click(await screen.findByRole('button', { name: 'Add response' }));
  await screen.findByRole('option', { name: 'Element closure' });
  await user.selectOptions(screen.getByLabelText('Calculation'), 'closure:v1');
  await user.selectOptions(screen.getByLabelText('Element'), 'carbon');
  await user.type(screen.getByLabelText('Label'), 'Carbon closure');
  await user.type(screen.getByLabelText('Maximum bracket gap (hours)'), '2');
  await user.click(screen.getByLabelText('Primary response'));
}

async function pick(user: User, name: string, role: string, metric: RegExp) {
  const picker = within(entry(name).getByRole('group', { name: role })).getByLabelText('Metric');
  await waitFor(() => expect(picker).toBeEnabled());
  await user.click(picker);
  await user.click(await screen.findByRole('option', { name: metric }));
}

async function editClosure(user: User) {
  const button = await screen.findByRole('button', { name: 'Edit response Carbon recovery' });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
}

afterEach(() => vi.unstubAllGlobals());

it.each([true, false])('sets the new gas form for cohort coverage %s', async (covered) => {
  const { user, put } = await setup([], undefined, species, covered);
  await addClosure(user);
  expect(screen.getByLabelText('Gas form')).toHaveValue(covered ? 'from_run_declaration' : '');
  await pick(user, 'Entry 1', 'Concentration', /^Glucose\b/);
  await user.click(save());
  await screen.findByText('Response changes saved.');
  const [body] = put.mock.calls[0];
  expect(body).toMatchObject({
    responses: [{ spec: { calculation: { method: 'closure:v1' } } }],
  });
  const spec = (body as { responses: { spec: unknown }[] }).responses[0].spec;
  if (covered) expect(spec).toHaveProperty('gas', { form: 'from_run_declaration' });
  else expect(spec).not.toHaveProperty('gas');
});

it('keeps an existing inline form when the whole cohort declares gas', async () => {
  const { user } = await setup([storedClosure], undefined, species, true);
  await editClosure(user);
  expect(screen.getByLabelText('Gas form')).toHaveValue('totals');
});

it('saves the three species in entry order with a descriptive objective and no range', async () => {
  const { user, put } = await setup();
  await addClosure(user);
  expect(screen.getByLabelText('Objective')).toHaveValue('descriptive');
  expect(screen.queryByLabelText(/Range low/)).not.toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Objective'), 'within_range');
  expect(screen.getByLabelText('Range low')).toHaveValue('');
  expect(screen.getByLabelText('Range high')).toHaveValue('');
  await user.selectOptions(screen.getByLabelText('Objective'), 'descriptive');
  expect(screen.getByRole('group', { name: 'Sampled volume' })).toBeVisible();
  await pick(user, 'Entry 1', 'Concentration', /^Glucose\b/);
  const glucoseDelivery = within(
    entry('Glucose').getByRole('group', { name: 'Delivered' })
  ).getByLabelText('Metric');
  await user.click(glucoseDelivery);
  expect(await screen.findByRole('option', { name: /Glucose feed/ })).toBeVisible();
  expect(screen.queryByRole('option', { name: /CO₂ delivered/ })).not.toBeInTheDocument();
  await user.keyboard('{Escape}');
  await user.click(addEntry());
  await pick(user, 'Entry 2', 'Optical density', /OD600/);
  await user.click(addEntry());
  await pick(user, 'Entry 3', 'Removed', /CO₂ removed/);
  await user.selectOptions(entry('Carbon dioxide').getByLabelText('Entry sort'), 'flow_only');
  await user.click(screen.getByLabelText('Oxygen absent'));
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith(
    {
      responses: [
        {
          label: 'Carbon closure',
          position: 1,
          objective: 'descriptive',
          target_value: null,
          range_low: null,
          range_high: null,
          is_primary: true,
          analysis_scale: 'raw',
          spec: {
            schema_version: 2,
            inputs: {},
            selection: {
              window: { kind: 'all' },
              quality: ['good'],
              missing_policy: 'no_result_with_reason',
            },
            calculation: {
              method: 'closure:v1',
              parameters: { max_bracket_gap_hours: 2, element: 'carbon' },
            },
            species: [
              { inputs: { concentration: glucoseAssay } },
              { inputs: { optical_density: measuredInput(opticalDensity.id) } },
              { inputs: { removed: measuredInput(carbonRemoved.id) }, sort: 'flow_only' },
            ],
            absent_gases: ['oxygen'],
          },
        },
      ],
    },
    etag
  );
});

it('requires an unmeasured sort and drops it when a measurement is added', async () => {
  const { user, put } = await setup();
  await addClosure(user);
  await pick(user, 'Entry 1', 'Delivered', /Glucose feed/);
  await user.click(save());
  expect(screen.getByText(/Choose an entry sort\./)).toBeVisible();
  expect(put).not.toHaveBeenCalled();
  await user.selectOptions(entry('Glucose').getByLabelText('Entry sort'), 'unassayed');
  await pick(user, 'Glucose', 'Concentration', /^Glucose\b/);
  expect(entry('Glucose').queryByLabelText('Entry sort')).not.toBeInTheDocument();
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith(
    {
      responses: [
        expect.objectContaining({
          spec: expect.objectContaining({
            species: [
              {
                inputs: {
                  concentration: glucoseAssay,
                  delivered: measuredInput(delivered.id),
                },
              },
            ],
          }),
        }),
      ],
    },
    etag
  );
});

it('links a species without a formula to its catalog row and refuses to save it', async () => {
  const { user, put } = await setup();
  await addClosure(user);
  await pick(user, 'Entry 1', 'Concentration', /Unknown material concentration/);
  const link = await screen.findByRole('link', { name: 'Unknown material in the species catalog' });
  expect(link).toHaveAttribute(
    'href',
    '/data-library/metrics?tab=species&species=unknown_material'
  );
  expect(link.closest('[role="alert"]')).toHaveTextContent('Not countable');
  await user.click(save());
  expect(screen.getByText(/Unknown material needs a formula/)).toBeVisible();
  expect(put).not.toHaveBeenCalled();
});

it.each([
  ['concentration', 'Concentration', /^Glucose\b/, 'Glucose is listed more than once.'],
  ['delivered', 'Delivered', /CO₂ delivered/, 'Carbon dioxide has no delivered input.'],
  ['absent', 'Removed', /CO₂ removed/, 'Carbon dioxide is declared absent.'],
  ['sort', 'Removed', /CO₂ removed/, 'An unmeasured carbon dioxide entry requires Flow only.'],
] as const)('rejects the invalid %s entry locally', async (kind, role, metric, message) => {
  const { user, put } = await setup();
  await addClosure(user);
  await pick(user, 'Entry 1', 'Concentration', /^Glucose\b/);
  await user.click(addEntry());
  if (kind === 'sort')
    await user.selectOptions(entry('Entry 2').getByLabelText('Entry sort'), 'unassayed');
  await pick(user, 'Entry 2', role, metric);
  if (kind === 'absent' || kind === 'delivered')
    await user.selectOptions(entry('Carbon dioxide').getByLabelText('Entry sort'), 'flow_only');
  if (kind === 'absent') await user.click(screen.getByLabelText('Carbon dioxide absent'));
  await user.click(save());
  expect(screen.getByText(`Carbon closure: Entry 2: ${message}`)).toBeVisible();
  expect(put).not.toHaveBeenCalled();
});

it('shows stored entry details and saves a label change without a new spec', async () => {
  const { user, put } = await setup([storedClosure]);
  await user.click(await screen.findByText('Definition details'));
  expect(screen.getByText('Element · Carbon')).toBeVisible();
  expect(await screen.findByText('Biomass · Optical density · OD600')).toBeVisible();
  await editClosure(user);
  expect(screen.queryByLabelText('Oxygen absent')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Carbon dioxide absent')).not.toBeInTheDocument();
  await user.clear(screen.getByLabelText('Label'));
  await user.type(screen.getByLabelText('Label'), 'Carbon balance');
  await user.click(screen.getByRole('radio', { name: 'Correction' }));
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith(
    {
      responses: [{ id: storedClosure.id, label: 'Carbon balance' }],
      change_reason: 'correction',
    },
    etag
  );
});

it('saves a label change on a stored closure whose species has since lost its formula', async () => {
  const withoutGlucoseFormula = species.map((row) =>
    row.code === 'glucose' ? { ...row, formula: null } : row
  );
  const { user, put } = await setup([storedClosure], undefined, withoutGlucoseFormula);
  await editClosure(user);
  await user.clear(screen.getByLabelText('Label'));
  await user.type(screen.getByLabelText('Label'), 'Carbon balance');
  await user.click(screen.getByRole('radio', { name: 'Correction' }));
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith(
    {
      responses: [{ id: storedClosure.id, label: 'Carbon balance' }],
      change_reason: 'correction',
    },
    etag
  );
});

it('preserves both gas totals and their signs when an entry is removed', async () => {
  const { user, put } = await setup([storedClosure]);
  await editClosure(user);
  await screen.findByRole('group', { name: 'Biomass' });
  await user.click(entry('Biomass').getByRole('button', { name: 'Remove entry' }));
  await user.click(screen.getByRole('radio', { name: 'Data curation' }));
  await user.click(save());
  await screen.findByText('Response changes saved.');
  expect(put).toHaveBeenCalledWith(
    {
      responses: [
        {
          id: storedClosure.id,
          spec: expect.objectContaining({
            species: [{ inputs: { concentration: glucoseAssay } }],
            gas: {
              form: 'totals',
              carbon_dioxide_release: {
                sign: 'reversed',
                total: measuredInput('aaaaaaaa-1111-4222-8333-444444444450'),
              },
              oxygen_uptake: {
                sign: 'as_named',
                total: measuredInput('aaaaaaaa-1111-4222-8333-444444444451'),
              },
            },
          }),
        },
      ],
      change_reason: 'data_curation',
    },
    etag
  );
});

it('places server refusals under the specified entry and input', async () => {
  const { user } = await setup(
    [],
    jsonResponse(
      {
        detail: {
          code: 'design_validation_failed',
          errors: [
            {
              pointer: '/responses/0/spec/species.1.concentration',
              code: 'balance_role_invalid',
              message: 'needs a different metric',
            },
            {
              pointer: '/responses/0/spec/species.1',
              code: 'balance_role_invalid',
              message: 'check the species',
            },
          ],
        },
      },
      { status: 422 }
    )
  );
  await addClosure(user);
  await pick(user, 'Entry 1', 'Optical density', /OD600/);
  await user.click(addEntry());
  await pick(user, 'Entry 2', 'Concentration', /^Glucose\b/);
  await user.click(save());
  const concentration = within(entry('Glucose').getByRole('group', { name: 'Concentration' }));
  expect(await concentration.findByRole('alert')).toHaveTextContent('needs a different metric');
  expect(entry('Glucose').getByText(/check the species/)).toBeVisible();
  expect(concentration.queryByText(/check the species/)).not.toBeInTheDocument();
});

it('previews the closure and labels repeat disagreements and role details', async () => {
  const { user, post } = await setup();
  await addClosure(user);
  await pick(user, 'Entry 1', 'Concentration', /^Glucose\b/);
  const preview = within(screen.getByRole('region', { name: 'Preview on a run' }));
  await user.selectOptions(
    preview.getByLabelText('Run'),
    await preview.findByRole('option', { name: /Fermenter A/ })
  );
  const button = preview.getByRole('button', { name: 'Preview on this run' });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  const panel = await screen.findByRole('region', { name: 'Preview result' });
  expect(panel).toHaveTextContent('Multiple acquisitions for Glucose · Concentration at 2 h');
  expect(panel).toHaveTextContent('Glucose · Concentration1 repeat disagreement');
  expect(panel).toHaveTextContent('Entry 2 · Concentration1 repeat disagreement');
  expect(post).toHaveBeenCalledWith({
    run_id: ids.run,
    spec: expect.objectContaining({
      calculation: {
        method: 'closure:v1',
        parameters: { element: 'carbon', max_bracket_gap_hours: 2 },
      },
      species: [{ inputs: { concentration: glucoseAssay } }],
    }),
  });
});
