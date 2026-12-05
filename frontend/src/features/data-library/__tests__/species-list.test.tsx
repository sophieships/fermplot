import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import type { Species } from '@/lib/api/endpoints/species';
import { MetricsPage } from '../components/metrics-page';

const mocks = vi.hoisted(() => ({ listMetrics: vi.fn(), listSpecies: vi.fn() }));

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: mocks.listMetrics } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);
vi.mock(
  '@/lib/api/endpoints/species',
  () =>
    ({ speciesAPI: { list: mocks.listSpecies } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/species')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace-a', hasRole: () => false, isLoading: false }),
}));
vi.mock('../hooks/use-metric-mutations', () => ({
  useMetricMutations: () => ({
    delete: { mutate: vi.fn() },
    review: { mutate: vi.fn(), isPending: false },
  }),
}));
vi.mock('../components/metric-form', () => ({ MetricForm: () => null }));

function species(code: string, overrides: Partial<Species> = {}): Species {
  return {
    code,
    name: code,
    formula: null,
    formula_kind: null,
    charge: 0,
    ash_fraction: null,
    carbon_fraction: null,
    nitrogen_fraction: null,
    fraction_source: null,
    alternative_names: [],
    inchikey: null,
    pubchem_cid: null,
    used_by_cells: 'not_known',
    gives: [],
    molar_mass: null,
    degree_of_reduction: null,
    version: 1,
    created_at: '2026-11-27T00:00:00Z',
    updated_at: '2026-11-27T00:00:00Z',
    ...overrides,
  };
}

const GLUCOSE = species('glucose', {
  name: 'Glucose',
  formula: 'C6H12O6',
  formula_kind: 'molecular',
  molar_mass: 180.156,
});
const BIOMASS = species('biomass', {
  name: 'Biomass',
  formula: 'CH1.8O0.5N0.2',
  formula_kind: 'empirical',
  ash_fraction: 0.05 / 1.05,
  molar_mass: 25.858,
});

function page(rows: Species[], total = rows.length, offset = 0) {
  return { species: rows, total, limit: 50, offset };
}

async function openSpeciesTab() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  await renderAt(
    '/',
    <QueryClientProvider client={client}>
      <MetricsPage />
    </QueryClientProvider>
  );
  await userEvent.click(await screen.findByRole('tab', { name: 'Species' }));
}

beforeEach(() => {
  mocks.listMetrics.mockReset().mockResolvedValue({ metrics: [], total: 0 });
  mocks.listSpecies.mockReset();
});

describe('species list', () => {
  it('labels a species whose formula kind is unfamiliar', async () => {
    mocks.listSpecies.mockResolvedValue(
      page([
        species('glucose', {
          formula: 'C6H12O6',
          formula_kind: 'structural' as Species['formula_kind'],
        }),
      ])
    );

    await openSpeciesTab();

    expect(await screen.findByText('Unknown formula kind')).toBeInTheDocument();
  });

  it('lists each species with its formula, ash and molar mass', async () => {
    mocks.listSpecies.mockResolvedValue(
      page([BIOMASS, GLUCOSE, species('amino_acids', { name: 'Amino acids' })])
    );

    await openSpeciesTab();

    const biomass = within((await screen.findByText('biomass')).closest('tr')!);
    const glucose = within(screen.getByText('glucose').closest('tr')!);
    const aminoAcids = within(screen.getByText('amino_acids').closest('tr')!);
    expect(biomass.getByText('per C')).toBeInTheDocument();
    expect(biomass.getByText('0.0476')).toBeInTheDocument();
    expect(biomass.getByText('25.858')).toBeInTheDocument();
    expect(glucose.getByText('C6H12O6')).toBeInTheDocument();
    expect(glucose.getByText('180.156')).toBeInTheDocument();
    expect(aminoAcids.getAllByText('—')).toHaveLength(3);
    expect(mocks.listSpecies).toHaveBeenCalledWith(
      { search: undefined, limit: 50, offset: 0 },
      expect.anything()
    );
  });

  it('pages through the catalogue and searches it from the first page', async () => {
    mocks.listSpecies.mockImplementation(({ offset }: { offset: number }) =>
      Promise.resolve(page([offset ? BIOMASS : GLUCOSE], 120, offset))
    );
    await openSpeciesTab();
    await screen.findByText('glucose');

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await screen.findByText('biomass');
    await userEvent.type(screen.getByRole('textbox', { name: 'Search species' }), 'gluc');

    await waitFor(() =>
      expect(mocks.listSpecies).toHaveBeenLastCalledWith(
        { search: 'gluc', limit: 50, offset: 0 },
        expect.anything()
      )
    );
    expect(mocks.listSpecies).toHaveBeenCalledWith(
      { search: undefined, limit: 50, offset: 50 },
      expect.anything()
    );
  });

  it('shows why the catalogue failed to load and loads it again on retry', async () => {
    mocks.listSpecies
      .mockRejectedValueOnce(new Error('Species service unavailable'))
      .mockResolvedValue(page([GLUCOSE]));
    await openSpeciesTab();

    expect(await screen.findByText('Species service unavailable')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('glucose')).toBeInTheDocument();
  });

  it('says when a search matches no species', async () => {
    mocks.listSpecies.mockResolvedValueOnce(page([GLUCOSE])).mockResolvedValue(page([]));
    await openSpeciesTab();
    await screen.findByText('glucose');

    await userEvent.type(screen.getByRole('textbox', { name: 'Search species' }), 'zzz');

    expect(await screen.findByText('No species match "zzz"')).toBeInTheDocument();
  });
});
