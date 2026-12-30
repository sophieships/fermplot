import { screen, waitFor, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import { studyEtag } from './api-fixtures';
import { delivered, glucose, opticalDensity, storedBalance } from './balance-response-fixtures';
import { storedClosureSpec } from './closure-response-fixtures';
import {
  massInput,
  massMetrics,
  massOptions,
  oxygen,
  storedMass,
  storedMassSpec,
} from './mass-closure-response-fixtures';
import { openResponses, type User } from './response-editor-harness';
import { ids } from './study-results-fixtures';

const etag = studyEtag();
const setup = (served: Parameters<typeof openResponses>[0] = {}) =>
  openResponses({ metrics: [glucose, delivered, opticalDensity], ...served });

const roleField = (role: string) => screen.getByRole('group', { name: role });
const metricPicker = (role: string) => within(roleField(role)).getByLabelText('Metric');
const gap = () => screen.getByLabelText('Maximum bracket gap (hours)');
const saveButton = () => screen.getByRole('button', { name: 'Save changes' });

async function addBalance(user: User, method = 'Net formation') {
  await user.click(await screen.findByRole('button', { name: 'Add response' }));
  await screen.findByRole('option', { name: method });
  await user.selectOptions(screen.getByLabelText('Calculation'), method);
  await user.type(screen.getByLabelText('Label'), method);
  await user.click(screen.getByLabelText('Primary response'));
}

async function pickMetric(user: User, role: string, metric: RegExp) {
  await waitFor(() => expect(metricPicker(role)).toBeEnabled());
  await user.click(metricPicker(role));
  await user.click(await screen.findByRole('option', { name: metric }));
}

it('offers the served amount methods and filters role pickers before saving a v2 spec', async () => {
  const { user, saves, api } = await setup();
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
  expect(api.lastRequest('get', '/api/metrics').query.get('quantity_kind')).toBe('concentration');
  expect(within(roleField('Concentration')).getByLabelText('Source')).toHaveValue('assay_results');
  await user.type(
    within(roleField('Concentration')).getByLabelText('Assay method (exact, optional)'),
    'HPLC'
  );
  await pickMetric(user, 'Delivered', /Glucose feed/);
  expect(api.lastRequest('get', '/api/metrics').query.get('quantity_kind')).toBe(
    'cumulative_amount_delivered'
  );
  expect(api.lastRequest('get', '/api/metrics').query.get('species')).toBe('glucose');
  await user.type(gap(), '0');
  await user.click(saveButton());
  await screen.findByText('Response changes saved.');
  expect(saves()).toEqual([
    [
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
      etag,
    ],
  ]);
});

it('blocks missing inputs, missing or negative gaps, and reversed intervals locally', async () => {
  const { user, saves } = await setup();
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
  expect(saves()).toEqual([]);
});

it('accepts optical density as the only formed input to yield', async () => {
  const { user, saves } = await setup();
  await addBalance(user, 'Yield');
  await pickMetric(user, 'Consumed concentration', /^Glucose\b/i);
  await pickMetric(user, 'Formed optical density', /OD600/);
  await user.type(gap(), '1');
  await user.click(saveButton());
  await screen.findByText('Response changes saved.');
  expect(saves()).toEqual([
    [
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
      etag,
    ],
  ]);
});

it('drops a chosen delivery even when switching back to a method that reads it', async () => {
  const { user } = await setup();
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
  const { user } = await setup({
    refusal: jsonResponse(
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
    ),
  });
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
  const { user, saves } = await setup({ responses: [storedBalance, unsupported] });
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
  expect(saves()).toEqual([
    [
      {
        responses: [{ id: storedBalance.id, label: 'Glucose balance' }],
        change_reason: 'correction',
      },
      etag,
    ],
  ]);
});

it('sends a changed spec and keeps the balance draft through a conflict reload', async () => {
  const { user, saves } = await setup({
    responses: [storedBalance],
    refusal: jsonResponse({}, { status: 412 }),
  });
  const edit = await screen.findByRole('button', { name: 'Edit response Glucose formed' });
  await waitFor(() => expect(edit).toBeEnabled());
  await user.click(edit);
  await user.clear(gap());
  await user.type(gap(), '3');
  await user.click(screen.getByRole('radio', { name: 'Protocol update' }));
  await user.click(saveButton());
  const load = await screen.findByRole('button', { name: 'Load latest responses' });
  expect(saves()).toEqual([
    [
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
      etag,
    ],
  ]);
  await user.click(load);
  const accept = await screen.findByRole('button', {
    name: 'Use reviewed revision for my changes',
  });
  expect(gap()).toHaveValue('3');
  await user.click(accept);
  await user.click(saveButton());
  await screen.findByText('Response changes saved.');
  expect(saves().at(-1)?.[1]).toBe(studyEtag('2'));
});

it('requires turnaround for whole-cycle productivity and saves it with the authored spec', async () => {
  const { user, saves } = await setup();
  await addBalance(user, 'Volumetric productivity');
  await pickMetric(user, 'Concentration', /glucose/i);
  await user.type(gap(), '10');
  await user.selectOptions(screen.getByLabelText('Productivity variant'), 'whole_cycle');
  await user.click(saveButton());
  expect(saves()).toEqual([]);
  await user.type(screen.getByLabelText('Turnaround (hours)'), '6');
  await user.click(saveButton());
  await waitFor(() => {
    expect(saves()).toEqual([
      [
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
        etag,
      ],
    ]);
  });
});

const setupMass = (served: Parameters<typeof openResponses>[0] = {}) =>
  openResponses({ methods: massOptions, metrics: massMetrics, ...served });

async function addMass(user: User) {
  await user.click(await screen.findByRole('button', { name: 'Add response' }));
  await screen.findByRole('option', { name: 'Mass closure' });
  await user.selectOptions(screen.getByLabelText('Calculation'), 'mass_closure:v1');
  await user.type(screen.getByLabelText('Label'), 'Mass closure');
  await user.type(gap(), '2');
  await user.click(screen.getByLabelText('Primary response'));
}

it('saves a mass closure with no authored vessel inputs', async () => {
  const { user, saves } = await setupMass();
  await addMass(user);
  await user.click(screen.getByLabelText('Carbon dioxide absent'));
  await pickMetric(user, 'Oxygen uptake', /^Oxygen total/);
  await user.click(saveButton());
  await screen.findByText('Response changes saved.');
  expect(saves()).toEqual([
    [
      {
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
      },
      etag,
    ],
  ]);
});

it('rejects a gas given and declared absent', async () => {
  const { user, saves } = await setupMass();
  await addMass(user);
  await pickMetric(user, 'Oxygen uptake', /^Oxygen total/);
  await user.click(screen.getByLabelText('Oxygen absent'));
  await user.click(saveButton());
  expect(screen.getByText(/Oxygen uptake is given and declared absent\./)).toBeVisible();
  expect(saves()).toEqual([]);
});

it('saves a label change without a spec', async () => {
  const { user, saves } = await setupMass({ responses: [storedMass] });
  const edit = await screen.findByRole('button', { name: 'Edit response Mass recovery' });
  await waitFor(() => expect(edit).toBeEnabled());
  await user.click(edit);
  await user.clear(screen.getByLabelText('Label'));
  await user.type(screen.getByLabelText('Label'), 'Mass balance');
  await user.click(screen.getByRole('radio', { name: 'Correction' }));
  await user.click(saveButton());
  await screen.findByText('Response changes saved.');
  expect(saves()).toEqual([
    [
      {
        responses: [{ id: storedMass.id, label: 'Mass balance' }],
        change_reason: 'correction',
      },
      etag,
    ],
  ]);
});

it('preserves the saved gas form when changing the bracket gap', async () => {
  const gas = storedClosureSpec.gas;
  const { user, saves } = await setupMass({
    responses: [
      {
        ...storedMass,
        active_spec: { ...storedMass.active_spec, spec: { ...storedMassSpec, gas } },
      },
    ],
  });
  const edit = await screen.findByRole('button', { name: 'Edit response Mass recovery' });
  await waitFor(() => expect(edit).toBeEnabled());
  await user.click(edit);
  await user.clear(gap());
  await user.type(gap(), '5');
  await user.click(screen.getByRole('radio', { name: 'Protocol update' }));
  await user.click(saveButton());
  await screen.findByText('Response changes saved.');
  expect(saves()).toEqual([
    [
      {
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
      },
      etag,
    ],
  ]);
});

it('previews the mass closure and identifies its solution in role details and repeats', async () => {
  const { user, previews } = await setupMass({
    previewed: {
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
  expect(previews()).toEqual([
    {
      run_id: ids.run,
      spec: expect.objectContaining({
        calculation: {
          method: 'mass_closure:v1',
          parameters: { max_bracket_gap_hours: 2 },
        },
      }),
    },
  ]);
});
