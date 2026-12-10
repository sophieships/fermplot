import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { chooseOption } from '@/__tests__/select-option';
import { renderWithProviders as render } from '@/__tests__/test-utils';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { type DeclaredSolution, runSolutionsAPI } from '@/lib/api/endpoints/run-solutions';
import { type Species, speciesAPI } from '@/lib/api/endpoints/species';
import { APIError } from '@/lib/api/errors';
import { RunSolutionsDialog } from '../components/run-solutions-dialog';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
vi.mock(
  '@/lib/api/endpoints/run-solutions',
  () =>
    ({
      runSolutionsAPI: { list: vi.fn(), declare: vi.fn(), replace: vi.fn(), remove: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/run-solutions')>
);
vi.mock(
  '@/lib/api/endpoints/species',
  () =>
    ({ speciesAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/species')
    >
);

const runId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const stock: DeclaredSolution = {
  id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  declaration: { name: 'Stock A', lines: [] },
  channel: null,
  holds: null,
  not_built: null,
  additions: [],
  actor_name: 'Scientist',
  declared_at: '2026-12-02T09:00:00Z',
};
const glucose: Species = {
  code: 'glucose',
  name: 'Glucose',
  formula: 'C6H12O6',
  formula_kind: 'molecular',
  charge: 0,
  ash_fraction: null,
  carbon_fraction: null,
  nitrogen_fraction: null,
  fraction_source: null,
  alternative_names: [],
  inchikey: null,
  pubchem_cid: null,
  used_by_cells: 'yes',
  citation: null,
  gives: [],
  molar_mass: 180.156,
  degree_of_reduction: null,
  version: 1,
  created_at: '2026-12-02T09:00:00Z',
  updated_at: '2026-12-02T09:00:00Z',
};
const metrics = [
  metricFixture('feed_mass', 'Feed mass', { quantity_kind: 'cumulative_mass_delivered' }),
  metricFixture('pump_volume', 'Pump volume', { quantity_kind: 'cumulative_volume_delivered' }),
  metricFixture('bottle', 'Bottle weight', { quantity_kind: 'bottle_mass' }),
  metricFixture('vessel_mass', 'Vessel mass', { quantity_kind: 'vessel_mass' }),
  metricFixture('feed_volume_rate_per_liter', 'Feed volume rate per liter', {
    quantity_kind: 'broth_volume_feed_rate',
  }),
];
const receipt = {
  receipt_id: 'receipt',
  operation: 'run.solution.declare',
  idempotency_key: 'key',
  status_code: 201,
  committed_at: '2026-12-02T09:30:00Z',
  result: { kind: 'run_solution' as const, id: stock.id, data_revision: '1' },
};

async function open(solutions: DeclaredSolution[] = [], action = 'Declare solution') {
  vi.mocked(runSolutionsAPI.list).mockResolvedValue({ run_id: runId, solutions });
  const user = userEvent.setup();
  await render(<RunSolutionsDialog runId={runId} open onOpenChange={vi.fn()} />);
  await user.click(await screen.findByRole('button', { name: action }));
  return user;
}

function line(number: number) {
  return within(screen.getByRole('group', { name: `Line ${number}` }));
}

async function chooseSpecies(user: ReturnType<typeof userEvent.setup>) {
  await user.click(line(1).getByLabelText('Species or ingredient'));
  await user.type(screen.getByRole('combobox', { name: 'Search species or ingredients' }), 'gluc');
  await user.click(await screen.findByRole('option', { name: 'Glucose glucose' }));
}

describe('SolutionForm', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(metricsAPI.list).mockResolvedValue({ metrics, total: metrics.length });
    vi.mocked(runSolutionsAPI.declare).mockResolvedValue(receipt);
    vi.mocked(runSolutionsAPI.replace).mockResolvedValue({
      ...receipt,
      operation: 'run.solution.replace',
      status_code: 200,
    });
    vi.mocked(speciesAPI.list).mockImplementation(async ({ search } = {}) => ({
      species: search === 'gluc' ? [glucose] : [],
      total: search === 'gluc' ? 1 : 0,
      limit: 50,
      offset: 0,
    }));
  });

  it('reports a failed metric catalogue and reads it again on retry without submitting', async () => {
    vi.mocked(metricsAPI.list).mockRejectedValueOnce(
      new APIError(500, 'Server Error', { detail: 'Metrics are offline.' })
    );
    const user = await open();

    expect(await screen.findByRole('alert')).toHaveTextContent('Metrics are offline.');
    await user.click(screen.getByRole('button', { name: 'Retry' }));

    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(runSolutionsAPI.declare).not.toHaveBeenCalled();
  });

  it('offers the fixed species units grouped by basis', async () => {
    const user = await open();
    await user.click(screen.getByRole('button', { name: 'Add line' }));
    await user.click(line(1).getByLabelText('Unit'));

    const units = (basis: string) =>
      within(screen.getByRole('group', { name: basis }))
        .getAllByRole('option')
        .map((option) => option.textContent);
    expect(units('Per volume')).toEqual(['g/L', 'mg/L', '% w/v', 'mM', 'M']);
    expect(units('Per mass')).toEqual(['g/kg', '% w/w']);
    expect(units('Volume fraction (v/v)')).toEqual(['mL/L', '% v/v']);
    expect(screen.getAllByRole('option')).toHaveLength(9);
  });

  it('requires a rate basis and sends the selected interpretation', async () => {
    const user = await open();
    await user.type(screen.getByRole('textbox', { name: 'Name' }), 'Feed pump');
    await chooseOption(
      screen.getByLabelText('Delivery channel'),
      'Feed volume rate per liter',
      user
    );
    await user.click(screen.getByRole('button', { name: 'Save' }));

    const basis = screen.getByRole('combobox', { name: 'Rate basis' });
    expect(basis).toHaveAccessibleDescription('Choose a rate basis.');
    expect(runSolutionsAPI.declare).not.toHaveBeenCalled();
    await chooseOption(basis, 'Per liter of initial broth volume', user);
    await user.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(runSolutionsAPI.declare).toHaveBeenCalledWith(
        runId,
        expect.objectContaining({
          channel_metric_id: 'id-feed_volume_rate_per_liter',
          rate_basis: 'initial_volume',
        }),
        expect.any(String)
      )
    );
  });

  it('asks for solution density when the line and delivery channel use different bases', async () => {
    const user = await open();
    await user.type(screen.getByRole('textbox', { name: 'Name' }), 'Feed A');
    await user.click(screen.getByRole('button', { name: 'Add line' }));
    await chooseSpecies(user);
    await user.type(line(1).getByLabelText('Value'), '500');
    await chooseOption(line(1).getByLabelText('Unit'), 'g/L', user);
    const channel = screen.getByLabelText('Delivery channel');
    const density = screen.getByRole('textbox', { name: 'Density (g/L)' });
    await chooseOption(channel, 'Pump volume', user);
    expect(density).not.toBeRequired();
    await chooseOption(channel, 'Feed mass', user);
    expect(density).toBeRequired();
    await chooseOption(channel, 'Bottle weight', user);
    expect(density).toBeRequired();
    await chooseOption(line(1).getByLabelText('Unit'), 'g/kg', user);
    expect(density).not.toBeRequired();
    await chooseOption(channel, 'Pump volume', user);
    expect(density).toBeRequired();
    await chooseOption(line(1).getByLabelText('Unit'), 'g/L', user);
    await chooseOption(channel, 'Feed mass', user);

    await user.click(screen.getByRole('button', { name: 'Save' }));
    expect(density).toHaveAccessibleDescription('Enter a density in g/L.');
    expect(density).toHaveValue('');
    expect(runSolutionsAPI.declare).not.toHaveBeenCalled();
    await user.type(density, '1186.45');
    await user.type(screen.getByRole('textbox', { name: 'Density source' }), 'Supplier sheet');
    await user.type(screen.getByLabelText('Lot'), 'Batch 5');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() =>
      expect(runSolutionsAPI.declare).toHaveBeenCalledWith(
        runId,
        {
          name: 'Feed A',
          lot: 'Batch 5',
          channel_metric_id: 'id-feed_mass',
          density: { form: 'constant', g_per_l: 1186.45, source: 'Supplier sheet' },
          lines: [{ kind: 'species', species: 'glucose', value: 500, unit: 'g/L' }],
        },
        expect.stringMatching(/^ui-/)
      )
    );
    expect(await screen.findByRole('heading', { name: 'Solutions' })).toBeVisible();
  });

  it('offers only delivery metrics and sends bottle settings only on a bottle channel', async () => {
    const user = await open();
    const channel = screen.getByLabelText('Delivery channel');
    await user.click(channel);
    const options = await screen.findAllByRole('option');
    expect(options.map((option) => option.textContent)).toEqual([
      'None',
      'Feed mass',
      'Pump volume',
      'Bottle weight',
      'Feed volume rate per liter',
    ]);
    await user.click(screen.getByRole('option', { name: 'Bottle weight' }));
    await user.type(screen.getByRole('textbox', { name: 'Name' }), 'Feed B');
    await user.click(screen.getByRole('button', { name: 'Save' }));
    const resolution = screen.getByRole('textbox', { name: 'Scale resolution (g)' });
    expect(resolution).toHaveAccessibleDescription('Enter the scale resolution in grams.');
    expect(runSolutionsAPI.declare).not.toHaveBeenCalled();
    await user.type(resolution, '2');
    await user.type(screen.getByLabelText('Bottle changes (elapsed h)'), '1.5, 3');
    await chooseOption(channel, 'Feed mass', user);
    expect(screen.queryByRole('textbox', { name: 'Scale resolution (g)' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Bottle changes (elapsed h)')).not.toBeInTheDocument();
    await chooseOption(channel, 'Bottle weight', user);
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(runSolutionsAPI.declare).toHaveBeenCalledWith(
      runId,
      {
        name: 'Feed B',
        channel_metric_id: 'id-bottle',
        bottle: { resolution_g: 2, change_hours: [1.5, 3] },
        lines: [],
      },
      expect.stringMatching(/^ui-/)
    );
  });

  it('sends the ingredient density and usage only with the applicable line', async () => {
    const user = await open();
    await user.type(screen.getByRole('textbox', { name: 'Name' }), 'Feed C');
    await user.click(screen.getByRole('button', { name: 'Add line' }));
    await chooseSpecies(user);
    expect(
      line(1).queryByRole('textbox', { name: 'Ingredient density (g/L)' })
    ).not.toBeInTheDocument();
    await chooseOption(line(1).getByLabelText('Unit'), '% v/v', user);
    await user.type(line(1).getByLabelText('Value'), '20');
    await user.type(line(1).getByRole('textbox', { name: 'Ingredient density (g/L)' }), '1200');
    await user.type(
      line(1).getByRole('textbox', { name: 'Ingredient density source' }),
      'Measurement'
    );
    await chooseOption(line(1).getByLabelText('Used by cells'), 'No', user);
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(runSolutionsAPI.declare).toHaveBeenCalledWith(
      runId,
      {
        name: 'Feed C',
        lines: [
          {
            kind: 'species',
            species: 'glucose',
            value: 20,
            unit: '% v/v',
            used_by_cells: 'no',
            density: { form: 'constant', g_per_l: 1200, source: 'Measurement' },
          },
        ],
      },
      expect.stringMatching(/^ui-/)
    );
  });

  it('replaces a solution with a stock dose and excludes itself from the stock choices', async () => {
    const other = {
      ...stock,
      id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
      declaration: { name: 'Stock B', lines: [] },
    };
    const user = await open([stock, other], 'Edit Stock A');
    await user.click(screen.getByRole('button', { name: 'Add line' }));
    await chooseOption(line(1).getByLabelText('Kind'), 'Stock solution', user);
    await user.click(line(1).getByLabelText('Stock solution'));
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(['Stock B']);
    await user.click(screen.getByRole('option', { name: 'Stock B' }));
    await user.click(line(1).getByLabelText('Unit'));
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'mL/L',
      '% v/v',
    ]);
    await user.click(screen.getByRole('option', { name: 'mL/L' }));
    expect(
      line(1).queryByRole('textbox', { name: 'Ingredient density (g/L)' })
    ).not.toBeInTheDocument();
    await user.type(line(1).getByLabelText('Value'), '20');
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(runSolutionsAPI.replace).toHaveBeenCalledWith(
      runId,
      'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
      {
        name: 'Stock A',
        lines: [
          {
            kind: 'solution',
            solution_id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
            value: 20,
            unit: 'mL/L',
          },
        ],
      },
      expect.stringMatching(/^ui-/)
    );
  });

  it.each([
    ['lines[2].unit', 'Unit', 'This species has no formula for molarity.'],
    ['density', 'Density (g/L)', 'The solution needs a density.'],
  ])('shows the server refusal on %s', async (field, label, message) => {
    vi.mocked(runSolutionsAPI.replace).mockRejectedValue(
      new APIError(422, 'Unprocessable Entity', {
        detail: { code: 'solution_invalid', field, message },
      })
    );
    const user = await open(
      [
        {
          ...stock,
          declaration: {
            name: 'Stock A',
            lines: [
              { kind: 'species', species: 'glucose', value: 20, unit: 'g/L' },
              { kind: 'species', species: 'glycerol', value: 15, unit: 'g/L' },
              { kind: 'species', species: 'biomass', value: 2, unit: 'mM' },
            ],
          },
        },
      ],
      'Edit Stock A'
    );
    await user.click(screen.getByRole('button', { name: 'Save' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(message);
    expect((label === 'Unit' ? line(3) : screen).getByLabelText(label)).toHaveAccessibleDescription(
      message
    );
    expect(line(1).getByLabelText('Unit')).not.toHaveAttribute('aria-invalid');
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Stock A');
  });
});
