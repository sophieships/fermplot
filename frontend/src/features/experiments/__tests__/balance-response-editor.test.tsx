import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { responseSaveReceipt } from '@/__tests__/fixtures/response';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import { ExperimentResponses } from '../components/experiment-responses';
import {
  balanceOptions,
  delivered,
  glucose,
  opticalDensity,
  storedBalance,
} from './balance-response-fixtures';

vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({ can: () => true, retains: () => true }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'scientist' } },
  }),
}));

const experiment = experimentFixture();
const etag = `"experiment:${experiment.id}:1"`;
const selectedMetrics = [glucose, delivered, opticalDensity];

function setup(responses: ResponseDefinition[] = [], refusal?: Response) {
  let revision = '1';
  const save = vi.fn<(body: unknown, tag: string | null) => void>();
  const metricSearch = vi.fn<(query: URLSearchParams) => void>();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init?: RequestInit) => {
      const { pathname, searchParams } = new URL(input);
      if (pathname === '/api/balance-methods') return jsonResponse(balanceOptions);
      if (pathname === '/api/units') return jsonResponse([]);
      if (pathname === '/api/metric-types/selected') {
        const ids = searchParams.getAll('ids');
        return jsonResponse({
          catalogue_epoch: '1',
          metrics: selectedMetrics.filter(({ id }) => ids.includes(id)),
        });
      }
      if (pathname === '/api/metrics') {
        metricSearch(searchParams);
        const metrics = selectedMetrics.filter(
          (metric) =>
            metric.quantity_kind === searchParams.get('quantity_kind') &&
            (!searchParams.has('species') || metric.species === searchParams.get('species'))
        );
        return jsonResponse({ metrics, total: metrics.length });
      }
      if (pathname === `/api/experiments/${experiment.id}`)
        return jsonResponse({ ...experiment, record_revision: revision });
      if (pathname === `/api/experiments/${experiment.id}/responses`) {
        if (init?.method === 'PUT') {
          save(JSON.parse(String(init.body)), new Headers(init.headers).get('If-Match'));
          revision = '2';
          if (refusal) {
            const response = refusal;
            refusal = undefined;
            return response;
          }
          return jsonResponse(responseSaveReceipt);
        }
        return jsonResponse(
          { responses, total: responses.length, limit: 20, offset: 0 },
          { headers: { etag: `"experiment:${experiment.id}:${revision}"` } }
        );
      }
      throw new Error(`Unexpected request to ${pathname}`);
    })
  );
  return {
    user: userEvent.setup(),
    save,
    metricSearch,
    rendered: renderAt('/', <ExperimentResponses experiment={experiment} active />, {
      wrapper: testQueryWrapper(),
    }),
  };
}

afterEach(() => vi.unstubAllGlobals());

const roleField = (role: string) => screen.getByRole('group', { name: role });
const metricPicker = (role: string) => within(roleField(role)).getByLabelText('Metric');
const gap = () => screen.getByLabelText('Maximum bracket gap (hours)');
const saveButton = () => screen.getByRole('button', { name: 'Save changes' });

async function addBalance(user: ReturnType<typeof userEvent.setup>, method = 'Net formation') {
  await user.click(await screen.findByRole('button', { name: 'Add response' }));
  await screen.findByRole('option', { name: method });
  await user.selectOptions(screen.getByLabelText('Calculation'), method);
  await user.type(screen.getByLabelText('Label'), method);
  await user.click(screen.getByLabelText('Primary response'));
}

async function pickMetric(user: ReturnType<typeof userEvent.setup>, role: string, metric: RegExp) {
  await waitFor(() => expect(metricPicker(role)).toBeEnabled());
  await user.click(metricPicker(role));
  await user.click(await screen.findByRole('option', { name: metric }));
}

it('offers the served amount methods and filters role pickers before saving a v2 spec', async () => {
  const { user, save, metricSearch, rendered } = setup();
  await rendered;
  await addBalance(user);
  const balances = within(screen.getByRole('group', { name: 'Balances' }));
  expect(balances.getAllByRole('option').map((option) => option.textContent)).toEqual([
    'Net formation',
    'Volumetric productivity',
    'Yield',
    'Growth rate on amounts',
  ]);
  expect(roleField('Sampled volume')).toBeVisible();
  expect(
    within(roleField('Delivered')).getByText(
      "Leave empty when the run's solutions record this feed."
    )
  ).toBeVisible();
  await pickMetric(user, 'Concentration', /^Glucose\b/i);
  expect(metricSearch.mock.lastCall?.[0].get('quantity_kind')).toBe('concentration');
  expect(within(roleField('Concentration')).getByLabelText('Source')).toHaveValue('assay_results');
  await user.type(
    within(roleField('Concentration')).getByLabelText('Assay method (exact, optional)'),
    'HPLC'
  );
  await pickMetric(user, 'Delivered', /Glucose feed/);
  expect(metricSearch.mock.lastCall?.[0].get('quantity_kind')).toBe('cumulative_amount_delivered');
  expect(metricSearch.mock.lastCall?.[0].get('species')).toBe('glucose');
  await user.type(gap(), '0');
  await user.click(saveButton());
  await screen.findByText('Response changes saved.');
  expect(save).toHaveBeenCalledWith(
    {
      responses: [
        {
          label: 'Net formation',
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
              concentration: {
                metric_id: glucose.id,
                source_kind: 'assay_results',
                acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
                assay_method: 'HPLC',
              },
              delivered: {
                metric_id: delivered.id,
                source_kind: 'measurements',
                acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
                assay_method: null,
              },
            },
            selection: {
              window: { kind: 'all' },
              quality: ['good'],
              missing_policy: 'no_result_with_reason',
            },
            calculation: { method: 'net_formation:v1', parameters: { max_bracket_gap_hours: 0 } },
          },
        },
      ],
    },
    etag
  );
});

it('blocks missing inputs, missing or negative gaps, and reversed intervals locally', async () => {
  const { user, save, rendered } = setup();
  await rendered;
  await addBalance(user);
  await user.click(saveButton());
  expect(screen.getByText(/Concentration: choose a metric/)).toBeVisible();
  expect(screen.getByText(/Maximum bracket gap: enter a finite number/)).toBeVisible();
  await pickMetric(user, 'Concentration', /^Glucose\b/i);
  await user.type(gap(), '-1');
  await user.selectOptions(screen.getByLabelText('Window'), 'Time interval');
  await user.type(screen.getByLabelText('Start (hours, source-relative)'), '4');
  await user.type(screen.getByLabelText('End (hours, source-relative)'), '2');
  await user.click(saveButton());
  expect(screen.getByText(/Maximum bracket gap must be at least 0/)).toBeVisible();
  expect(screen.getByText(/The window start must not exceed its end/)).toBeVisible();
  expect(save).not.toHaveBeenCalled();
});

it('accepts optical density as the only formed input to yield', async () => {
  const { user, save, rendered } = setup();
  await rendered;
  await addBalance(user, 'Yield');
  await pickMetric(user, 'Consumed concentration', /^Glucose\b/i);
  await pickMetric(user, 'Formed optical density', /OD600/);
  await user.type(gap(), '1');
  await user.click(saveButton());
  await screen.findByText('Response changes saved.');
  expect(save).toHaveBeenCalledWith(
    {
      responses: [
        expect.objectContaining({
          spec: expect.objectContaining({
            inputs: {
              consumed_concentration: expect.objectContaining({ metric_id: glucose.id }),
              formed_optical_density: expect.objectContaining({ metric_id: opticalDensity.id }),
            },
            calculation: { method: 'yield:v1', parameters: { max_bracket_gap_hours: 1 } },
          }),
        }),
      ],
    },
    etag
  );
});

it('drops a chosen delivery even when switching back to a method that reads it', async () => {
  const { user, rendered } = setup();
  await rendered;
  await addBalance(user);
  await pickMetric(user, 'Concentration', /^Glucose\b/i);
  await pickMetric(user, 'Delivered', /Glucose feed/);
  const calculation = screen.getByLabelText('Calculation');
  await user.selectOptions(calculation, 'Growth rate on amounts');
  expect(screen.queryByRole('group', { name: 'Delivered' })).not.toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText('Calculation'), 'Net formation');
  expect(metricPicker('Delivered')).toHaveTextContent('Choose a metric');
  await waitFor(() => expect(metricPicker('Concentration')).toHaveTextContent('Glucose (glucose)'));
});

it('puts a role refusal and its server message under the affected input', async () => {
  const { user, rendered } = setup(
    [],
    jsonResponse(
      {
        detail: {
          code: 'design_validation_failed',
          errors: [
            {
              pointer: '/responses/0/spec/inputs/concentration',
              code: 'balance_role_invalid',
              message: 'is held in a molar unit, and species glucose has no formula',
            },
          ],
        },
      },
      { status: 422 }
    )
  );
  await rendered;
  await addBalance(user);
  await pickMetric(user, 'Concentration', /^Glucose\b/i);
  await user.type(gap(), '1');
  await user.click(saveButton());
  expect(await within(roleField('Concentration')).findByRole('alert')).toHaveTextContent(
    'Net formation — Concentration: is held in a molar unit, and species glucose has no formula'
  );
});

it('edits an offered stored balance in the active batch and saves only a changed label', async () => {
  const unsupported: ResponseDefinition = {
    ...storedBalance,
    id: 'eeeeeeee-1111-4222-8333-444444444445',
    label: 'Specific rate',
    position: 2,
    is_primary: false,
    active_spec: {
      ...storedBalance.active_spec,
      method: 'specific_rate:v1',
      metric_id: null,
      inputs: [],
      spec: {
        ...storedBalance.active_spec.spec,
        schema_version: 2,
        inputs: {},
        selection: {
          window: { kind: 'all' },
          quality: ['good'],
          missing_policy: 'no_result_with_reason',
        },
        calculation: {
          method: 'specific_rate:v1',
          parameters: { max_bracket_gap_hours: 1, direction: 'formation' },
        },
      },
      output_basis: null,
      output_unit_symbol: 'g/(g·h)',
    },
  };
  const { user, save, rendered } = setup([storedBalance, unsupported]);
  await rendered;
  const row = await screen.findByRole('row', { name: /Glucose formed/ });
  await user.click(within(row).getByText('Definition details'));
  expect(await within(row).findByText('Concentration · Glucose')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Edit response Specific rate' })).toBeDisabled();
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Edit all active' })).toBeEnabled()
  );
  await user.click(screen.getByRole('button', { name: 'Edit all active' }));
  const label = screen.getByLabelText('Label');
  expect(label).toHaveValue('Glucose formed');
  expect(gap()).toHaveValue('2');
  await user.clear(label);
  await user.type(label, 'Glucose balance');
  await user.click(screen.getByRole('radio', { name: 'Correction' }));
  await user.click(saveButton());
  await screen.findByText('Response changes saved.');
  expect(save).toHaveBeenCalledWith(
    {
      responses: [{ id: storedBalance.id, label: 'Glucose balance' }],
      change_reason: 'correction',
    },
    etag
  );
});

it('sends a changed spec and keeps the balance draft through a conflict reload', async () => {
  const { user, save, rendered } = setup([storedBalance], jsonResponse({}, { status: 412 }));
  await rendered;
  const edit = await screen.findByRole('button', { name: 'Edit response Glucose formed' });
  await waitFor(() => expect(edit).toBeEnabled());
  await user.click(edit);
  await user.clear(gap());
  await user.type(gap(), '3');
  await user.click(screen.getByRole('radio', { name: 'Protocol update' }));
  await user.click(saveButton());
  const load = await screen.findByRole('button', { name: 'Load latest responses' });
  expect(save).toHaveBeenCalledWith(
    {
      responses: [
        {
          id: storedBalance.id,
          spec: {
            ...storedBalance.active_spec.spec,
            calculation: { method: 'net_formation:v1', parameters: { max_bracket_gap_hours: 3 } },
          },
        },
      ],
      change_reason: 'protocol_update',
    },
    etag
  );
  await user.click(load);
  const accept = await screen.findByRole('button', {
    name: 'Use reviewed revision for my changes',
  });
  expect(gap()).toHaveValue('3');
  await user.click(accept);
  await user.click(saveButton());
  await screen.findByText('Response changes saved.');
  expect(save.mock.lastCall?.[1]).toBe(`"experiment:${experiment.id}:2"`);
});

it('requires turnaround for whole-cycle productivity and saves it with the authored spec', async () => {
  const { user, save, rendered } = setup();
  await rendered;
  await addBalance(user, 'Volumetric productivity');
  await pickMetric(user, 'Concentration', /glucose/i);
  await user.type(gap(), '10');
  await user.selectOptions(screen.getByLabelText('Productivity variant'), 'whole_cycle');
  await user.click(saveButton());
  expect(save).not.toHaveBeenCalled();
  await user.type(screen.getByLabelText('Turnaround (hours)'), '6');
  await user.click(saveButton());
  await waitFor(() => {
    expect(save).toHaveBeenCalledWith(
      expect.objectContaining({
        responses: [
          expect.objectContaining({
            spec: expect.objectContaining({
              calculation: {
                method: 'volumetric_productivity:v1',
                parameters: {
                  max_bracket_gap_hours: 10,
                  variant: 'whole_cycle',
                  turnaround_hours: 6,
                },
              },
              selection: expect.objectContaining({ window: { kind: 'all' } }),
            }),
          }),
        ],
      }),
      etag
    );
  });
});
