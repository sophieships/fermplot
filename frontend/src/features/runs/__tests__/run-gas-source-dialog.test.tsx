import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { runDataWireFixture, runDetailFixture } from '@/__tests__/fixtures/run';
import { dryAirGasSource, GAS_SOURCE_MISSING } from '@/__tests__/fixtures/run-gas';
import { jsonResponse } from '@/__tests__/json-response';
import { chooseOption } from '@/__tests__/select-option';
import { renderWithProviders } from '@/__tests__/test-utils';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { GasSourceDeclaration } from '@/lib/api/endpoints/run-gas';
import type { components } from '@/lib/api/generated/openapi';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import { RunActionsMenu } from '../components/run-actions-menu';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

const run = runDetailFixture({ data_revision: '7' });
const declaredRun = runDetailFixture({ data_revision: '7', has_gas_source: true });
const metrics = [
  metricFixture('air', 'Air feed', {
    quantity_kind: 'inlet_gas_flow',
    default_unit_id: 'unit-flow',
  }),
  metricFixture('exhaust_o2', 'Exhaust O₂', {
    quantity_kind: 'outlet_gas_fraction',
    species: 'oxygen',
  }),
  metricFixture('exhaust_co2', 'Exhaust CO₂', {
    quantity_kind: 'outlet_gas_fraction',
    species: 'carbon_dioxide',
  }),
  metricFixture('exhaust_water', 'Exhaust water', {
    quantity_kind: 'outlet_gas_fraction',
    species: 'water',
  }),
  metricFixture('exhaust_flow', 'Exhaust flow', {
    quantity_kind: 'outlet_gas_flow',
    default_unit_id: 'unit-flow',
  }),
  metricFixture('exhaust_nitrogen', 'Exhaust nitrogen', {
    quantity_kind: 'outlet_gas_fraction',
    species: 'dinitrogen',
  }),
  metricFixture('inlet_water', 'Air feed water', {
    quantity_kind: 'inlet_gas_fraction',
    species: 'water',
  }),
  metricFixture('analyzer', 'Analyzer sample flow', {
    quantity_kind: 'analyser_sample_flow',
    default_unit_id: 'unit-flow',
  }),
];

const channels = metrics.map((metric): components['schemas']['RunDataVariable'] => {
  const descriptor = fixtureDescriptor(run.id, { metric_id: metric.id });
  return {
    acquisition_id: 'acq-1',
    descriptor: { ...descriptor, acquisition: { ...descriptor.acquisition, id: 'acq-1' } },
    series_id: metric.code,
    variable_name: metric.code,
    variable_display_name: metric.display_name,
    unit: null,
    observation_origins: [],
    times: [],
    values: [],
    qualities: [],
    breaks: [],
    median_interval_hours: null,
    terminal_gap_reason: null,
    original_point_count: 0,
    downsampled: false,
  };
});
const units = [
  unitFixture({
    id: 'unit-flow',
    symbol: 'mol/h',
    name: 'Molar flow',
    unit_type: 'flow',
    base_unit_id: null,
  }),
];
const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  fetchMock.mockReset().mockImplementation(async (url, init) => {
    const path = new URL(String(url)).pathname;
    if (path.endsWith('/metrics')) return jsonResponse({ metrics, total: metrics.length });
    if (path.endsWith('/units')) return jsonResponse(units);
    if (path.endsWith('/data')) return jsonResponse(runDataWireFixture({ variables: channels }));
    if (path.endsWith('/gas-series')) return jsonResponse(GAS_SOURCE_MISSING, { status: 422 });
    if (path.endsWith('/gas-source') && init?.method === 'PUT')
      return jsonResponse(
        {
          detail: {
            code: 'gas_source_invalid',
            field: 'gas.outlet.oxygen',
            message: 'No channel with this acquisition selection and metric is on the run.',
          },
        },
        { status: 422 }
      );
    if (path.endsWith('/gas-source')) return jsonResponse(GAS_SOURCE_MISSING, { status: 422 });
    throw new Error(`Unexpected request to ${path}`);
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

async function openGasSource(target = run) {
  const user = userEvent.setup();
  await renderWithProviders(
    <RunActionsMenu run={target} workspaceRole="scientist" onArchived={vi.fn()} />
  );
  await user.click(screen.getByRole('button', { name: 'More run actions' }));
  await user.click(screen.getByRole('menuitem', { name: 'Gas source' }));
  await screen.findByRole('dialog', { name: 'Gas source' });
  await screen.findByLabelText('Outlet fraction basis');
  return user;
}

it('declares the selected composition with its idempotency key and attaches a refusal to its outlet field', async () => {
  const user = await openGasSource();
  await chooseOption(screen.getByLabelText('Outlet fraction basis'), 'Dry', user);
  await chooseOption(screen.getByLabelText('Outlet oxygen'), 'Exhaust O₂', user);
  await chooseOption(screen.getByLabelText('Outlet carbon dioxide'), 'Exhaust CO₂', user);
  await user.type(screen.getByLabelText('Inlet name'), 'Air');
  await user.click(screen.getByLabelText('Inlet flow'));
  expect(screen.queryByRole('option', { name: 'Analyzer sample flow' })).not.toBeInTheDocument();
  await user.click(await screen.findByRole('option', { name: 'Air feed' }));
  await chooseOption(screen.getByLabelText('Inlet flow basis'), 'Dry', user);
  await chooseOption(screen.getByLabelText('Inlet fraction basis'), 'Dry', user);
  await chooseOption(screen.getByLabelText('Inlet oxygen'), 'Constant mole fraction', user);
  await user.type(screen.getByLabelText('Inlet oxygen mole fraction'), '0.2095');
  await chooseOption(screen.getByLabelText('Inlet carbon dioxide'), 'Constant mole fraction', user);
  await user.type(screen.getByLabelText('Inlet carbon dioxide mole fraction'), '0.0004');
  await user.type(screen.getByLabelText('Fixed working volume (L)'), '2');
  await user.click(screen.getByRole('button', { name: 'Save' }));

  const oxygen = screen.getByLabelText('Outlet oxygen');
  await waitFor(() =>
    expect(oxygen).toHaveAccessibleDescription(
      'No channel with this acquisition selection and metric is on the run.'
    )
  );
  expect(oxygen).toHaveAttribute('aria-invalid', 'true');
  const write = fetchMock.mock.calls.find(([, init]) => init?.method === 'PUT');
  expect(write?.[0]).toEqual(expect.stringContaining(`/api/runs/${run.id}/gas-source`));
  const headers = new Headers(write?.[1]?.headers);
  expect(headers.get('Idempotency-Key')).toBeTruthy();
  const input = (metricId: string) => ({
    metric_id: metricId,
    source_kind: 'measurements',
    acquisition_selection: { policy: 'unique_eligible_acquisition:v1' },
  });
  expect(JSON.parse(String(write?.[1]?.body))).toEqual({
    gas: {
      form: 'composition',
      lines: {
        Air: {
          flow: input('id-air'),
          flow_basis: 'dry',
          fraction_basis: 'dry',
          oxygen: { constant: 0.2095 },
          carbon_dioxide: { constant: 0.0004 },
          inert: null,
          water: null,
        },
      },
      outlet: {
        fraction_basis: 'dry',
        oxygen: input('id-exhaust_o2'),
        carbon_dioxide: input('id-exhaust_co2'),
        flow: null,
        inert: null,
        water: null,
      },
    },
    volume_l: 2,
  });
});

it('prefills a stored declaration and marks its removed acquisition on the outlet oxygen field', async () => {
  const { gas } = dryAirGasSource;
  const saved = {
    gas: {
      ...gas,
      lines: {
        Air: {
          ...gas.lines.Air,
          inert: { constant: 0.79 },
          water: { metric_id: 'id-inlet_water', source_kind: 'measurements' },
        },
      },
      outlet: {
        ...gas.outlet,
        fraction_basis: 'wet',
        oxygen: {
          ...gas.outlet.oxygen,
          acquisition_selection: {
            policy: 'explicit_per_run:v1',
            bindings: [{ run_id: run.id, acquisition_id: 'removed-acq' }],
          },
        },
        water: { metric_id: 'id-exhaust_water', source_kind: 'measurements' },
        flow: {
          flow: { metric_id: 'id-exhaust_flow', source_kind: 'measurements' },
          basis: 'dry',
        },
        inert: {
          gas: 'nitrogen',
          fraction: { metric_id: 'id-exhaust_nitrogen', source_kind: 'measurements' },
        },
      },
    },
    volume_l: 3,
  } satisfies GasSourceDeclaration;
  const message = 'Expected one eligible acquisition with compatible units and distinct times.';
  const request = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url, init) => {
    if (String(url).endsWith('/gas-source')) return jsonResponse(saved);
    if (String(url).endsWith('/gas-series'))
      return jsonResponse(
        { detail: { code: 'gas_source_invalid', field: 'gas.outlet.oxygen', message } },
        { status: 422 }
      );
    return request(url, init);
  });
  const user = await openGasSource(declaredRun);

  expect(screen.getByLabelText('Inlet name')).toHaveValue('Air');
  expect(screen.getByLabelText('Inlet oxygen mole fraction')).toHaveValue('0.2095');
  expect(screen.getByLabelText('Inlet carbon dioxide mole fraction')).toHaveValue('0.0004');
  expect(screen.getByLabelText('Inlet inert fraction mole fraction')).toHaveValue('0.79');
  expect(screen.getByLabelText('Fixed working volume (L)')).toHaveValue('3');
  for (const [field, value] of Object.entries({
    'Inlet flow': 'Air feed',
    'Inlet flow basis': 'Dry',
    'Inlet fraction basis': 'Dry',
    'Inlet oxygen': 'Constant mole fraction',
    'Inlet carbon dioxide': 'Constant mole fraction',
    'Inlet inert fraction': 'Constant mole fraction',
    'Inlet water': 'Air feed water',
    'Outlet fraction basis': 'Wet',
    'Outlet carbon dioxide': 'Exhaust CO₂',
    'Outlet water': 'Exhaust water',
    'Outlet flow': 'Exhaust flow',
    'Outlet flow basis': 'Dry',
    'Inert gas': 'Nitrogen',
    'Outlet inert fraction': 'Exhaust nitrogen',
  })) {
    expect(screen.getByLabelText(field)).toHaveTextContent(value);
  }
  const oxygen = screen.getByLabelText('Outlet oxygen');
  expect(oxygen).toHaveTextContent('Exhaust O₂ · Unavailable · removed-acq');
  expect(oxygen).toHaveAccessibleDescription(message);
  expect(oxygen).toHaveAttribute('aria-invalid', 'true');
  await chooseOption(oxygen, 'Exhaust O₂ · acq-1', user);
  expect(oxygen).toHaveTextContent('Exhaust O₂ · acq-1');
  expect(oxygen).not.toHaveAttribute('aria-invalid');
});

it('opens a stored declaration and shows the gas series failure inside the form', async () => {
  const request = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url, init) => {
    if (String(url).endsWith('/gas-source')) return jsonResponse(dryAirGasSource);
    if (String(url).endsWith('/gas-series'))
      return jsonResponse({ detail: 'Gas series is unavailable.' }, { status: 500 });
    return request(url, init);
  });

  await openGasSource(declaredRun);

  const save = screen.getByRole('button', { name: 'Save' });
  expect(screen.getByLabelText('Inlet name')).toHaveValue('Air');
  expect(save).toBeEnabled();
  expect(await within(save.closest('form')!).findByRole('alert')).toHaveTextContent(
    'Gas series is unavailable.'
  );
  expect(save).toBeEnabled();
});
