import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { Species } from '@/lib/api/endpoints/species';
import { MetricsPage } from '../components/metrics-page';

let api: ReturnType<typeof stubApiFetch>;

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
    citation: null,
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

const speciesQueries = () =>
  api.requestsTo('get', '/api/species').map(({ query }) => Object.fromEntries(query));

async function openSpeciesTab() {
  await renderApp(<MetricsPage />, { url: '/data-library/metrics' });
  await userEvent.click(await screen.findByRole('tab', { name: 'Species' }));
}

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', '/api/metrics', { metrics: [], total: 0, limit: 50, offset: 0 });
});

describe('species list', () => {
  it('pages through the catalogue and searches it from the first page', async () => {
    api.on('get', '/api/species', ({ query }) => {
      const offset = Number(query.get('offset'));
      return page([offset ? BIOMASS : GLUCOSE], 120, offset);
    });
    await openSpeciesTab();
    await screen.findByText('glucose');
    expect(screen.getByText('180.156')).toBeVisible();

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await screen.findByText('biomass');
    expect(screen.getByText('0.0476')).toBeVisible();
    expect(screen.getByText('25.858')).toBeVisible();
    await userEvent.type(screen.getByRole('textbox', { name: 'Search species' }), 'gluc');

    await waitFor(() =>
      expect(speciesQueries()).toEqual([
        { limit: '50', offset: '0' },
        { limit: '50', offset: '50' },
        { search: 'gluc', limit: '50', offset: '0' },
      ])
    );
  });
});
