import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { dryAirGasSource, GAS_SOURCE_MISSING } from '@/__tests__/fixtures/run-gas';
import { jsonResponse } from '@/__tests__/json-response';
import { chooseOption } from '@/__tests__/select-option';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { RunActionsMenu } from '../components/run-actions-menu';
import { renderWithProviders } from './test-utils';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

const run = runDetailFixture({ data_revision: '7' });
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
  metricFixture('analyzer', 'Analyzer sample flow', {
    quantity_kind: 'analyser_sample_flow',
    default_unit_id: 'unit-flow',
  }),
];

const channels = metrics.map((metric) => ({
  acquisition_id: 'acq-1',
  descriptor: { metric_id: metric.id, acquisition: { source_kind: 'timeseries', id: 'acq-1' } },
}));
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
    if (path.endsWith('/data')) return jsonResponse({ variables: channels });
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
    throw new Error(`Unexpected request to ${path}`);
  });
  vi.stubGlobal('fetch', fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

async function openGasSource() {
  const user = userEvent.setup();
  await renderWithProviders(
    <RunActionsMenu run={run} workspaceRole="scientist" onArchived={vi.fn()} />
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
  const write = fetchMock.mock.calls.find(([url]) => String(url).endsWith('/gas-source'));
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

it('opens a saved declaration with its inputs selected for correction', async () => {
  const request = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation((url, init) =>
    String(url).endsWith('/gas-series')
      ? Promise.resolve(
          jsonResponse({ gas_source: { ...dryAirGasSource, volume_l: 3 }, series: [] })
        )
      : request(url, init)
  );
  await openGasSource();

  expect(screen.getByLabelText('Inlet name')).toHaveValue('Air');
  expect(screen.getByLabelText('Inlet flow')).toHaveTextContent('Air feed');
  expect(screen.getByLabelText('Outlet oxygen')).toHaveTextContent('Exhaust O₂');
  expect(screen.getByLabelText('Inlet oxygen mole fraction')).toHaveValue('0.2095');
  expect(screen.getByLabelText('Fixed working volume (L)')).toHaveValue('3');
});
