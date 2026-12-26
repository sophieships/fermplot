import { render, screen, within } from '@testing-library/react';
import * as echarts from 'echarts/core';
import { SVGRenderer } from 'echarts/renderers';
import { useEffect, useRef } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { selectedMetricFixture } from '@/__tests__/fixtures/response';
import { jsonResponse } from '@/__tests__/json-response';
import { testQueryWrapper } from '@/__tests__/query-client';
import type { AnalysisRunListItem } from '@/lib/api/endpoints/analysis';
import type { components } from '@/lib/api/generated/openapi';
import { StudyResponseClosureCards } from '../closure-distribution-card';
import { carbonLedger, studyClosure, terms } from './analysis-tab-fixtures';

vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));
vi.mock('@/components/charts/echart', () => ({
  EChart: ({ option }: { option: echarts.EChartsCoreOption }) => {
    const container = useRef<HTMLDivElement>(null);
    useEffect(() => {
      const chart = echarts.init(container.current, undefined, {
        renderer: 'svg',
        width: 700,
        height: 160,
      });
      chart.setOption(option);
      return () => chart.dispose();
    }, [option]);
    return <div ref={container} data-testid="closure-chart" />;
  },
}));
echarts.use([SVGRenderer]);
afterEach(() => vi.unstubAllGlobals());

type ElementLedger = components['schemas']['RetainedElementClosure'];

function renderClosures(runs: AnalysisRunListItem[]) {
  return render(
    runs.map((analysis) => <StudyResponseClosureCards key={analysis.id} analysis={analysis} />),
    { wrapper: testQueryWrapper() }
  );
}

function expectShareTotal(table: HTMLElement) {
  const shares = within(table)
    .getAllByRole('cell')
    .map((cell) => cell.textContent ?? '');
  const total = shares
    .filter((share) => share.endsWith('%'))
    .reduce((sum, share) => sum + Number.parseFloat(share), 0);
  expect(total).toBeCloseTo(100, 4);
}

const glucoseMetric = selectedMetricFixture({
  id: 'aaaaaaaa-1111-4222-8333-444444444444',
  species: 'substrate_a',
});
const storedClosureInputs = {
  species: [{ inputs: { concentration: { metric_id: glucoseMetric.id } } }],
};

function serveGlucoseCatalog() {
  vi.stubGlobal('fetch', async (request: string) => {
    const { pathname, searchParams } = new URL(request);
    if (
      pathname === '/api/metric-types/selected' &&
      searchParams.getAll('ids').includes(glucoseMetric.id)
    ) {
      return jsonResponse({ metrics: [glucoseMetric] });
    }
    if (pathname === '/api/species' && searchParams.get('name') === 'substrate_a') {
      return jsonResponse({ species: [{ code: 'substrate_a', name: 'Glucose' }] });
    }
    throw new Error(`Unexpected request to ${pathname}`);
  });
}

describe('Study response closure cards', () => {
  it('shows the anaerobic carbon and electron closures with their ledgers', async () => {
    const electronLedger: ElementLedger = {
      ...carbonLedger,
      element: 'electrons',
      terms: {
        glucose: terms({ delivered_mol: 24 }),
        ethanol: terms({ end_mol: 21.6 }),
        biomass: terms({ end_mol: 2.1 }),
      },
      basis: { glucose: 'liquid', ethanol: 'broth', biomass: 'broth' },
      totals: {
        ...carbonLedger.totals,
        in_mol: 24,
        out_mol: 0,
        accumulated_mol: 23.7,
        unaccounted_mol: 0.3,
        unaccounted_if_used_mol: 0.3,
        closure: 0.9875000000000001,
        closure_if_used: 0.9875000000000001,
      },
    };
    renderClosures([
      studyClosure('Carbon recovery', { closure: carbonLedger }),
      studyClosure(
        'Electron recovery',
        { value: 0.9875000000000001, closure: electronLedger },
        {
          absent_gases: ['oxygen'],
        }
      ),
    ]);

    const carbon = within(await screen.findByRole('region', { name: /Carbon recovery/ }));
    expect(carbon.getByText('Net-conversion basis')).toBeVisible();
    expect(carbon.getByText('0.9833 mol/mol')).toBeVisible();
    expect(carbon.getByText('+0.1 mol C')).toBeVisible();
    expect(carbon.queryByText(/% of input/)).not.toBeInTheDocument();
    expect(carbon.getByText('Controller')).toBeVisible();
    expect(within(carbon.getByRole('row', { name: /Glucose/ })).getByText('Liquid')).toBeVisible();
    expect(within(carbon.getByRole('row', { name: /Ethanol/ })).getByText('60%')).toBeVisible();
    expect(
      within(carbon.getByRole('row', { name: /Carbon dioxide/ })).getByText('30%')
    ).toBeVisible();
    expect(carbon.getByRole('row', { name: 'Unaccounted 1.6667%' })).toBeVisible();
    expectShareTotal(carbon.getByRole('table', { name: 'Share of input' }));

    const electrons = within(screen.getByRole('region', { name: /Electron recovery/ }));
    expect(electrons.getByText('Net-conversion basis')).toBeVisible();
    expect(electrons.getByText('0.9875 mol/mol')).toBeVisible();
    expect(electrons.getByText('+0.3 mol e⁻')).toBeVisible();
    expect(electrons.queryByRole('row', { name: /Oxygen uptake/ })).not.toBeInTheDocument();
    expect(electrons.getByRole('row', { name: 'Unaccounted 1.25%' })).toBeVisible();
    expectShareTotal(electrons.getByRole('table', { name: 'Share of input' }));
  });

  it('prints a ratio near 1 on its own side of 1', async () => {
    renderClosures([
      studyClosure('Under', { value: 0.99996, closure: carbonLedger }),
      studyClosure('Over', { value: 1.00006, closure: carbonLedger }),
    ]);

    const under = within(await screen.findByRole('region', { name: /Under/ }));
    expect(under.getByText('0.99996 mol/mol')).toBeVisible();
    const over = within(screen.getByRole('region', { name: /Over/ }));
    expect(over.getByText('1.0001 mol/mol')).toBeVisible();
  });

  it('includes the signed oxygen term in the electron shares', async () => {
    const electronLedger: ElementLedger = {
      ...carbonLedger,
      element: 'electrons',
      terms: {
        glucose: terms({ start_mol: 24 }),
        biomass: terms({ end_mol: 12, withdrawn_mol: 1.2, removed_mol: 0.6 }),
      },
      basis: { glucose: 'liquid', biomass: 'broth', oxygen: 'broth' },
      totals: {
        ...carbonLedger.totals,
        in_mol: 24,
        out_mol: 10.8,
        oxygen_mol: 9,
        accumulated_mol: 12,
        unaccounted_mol: 1.2,
        unaccounted_if_used_mol: 1.2,
        closure: 0.95,
        closure_if_used: 0.95,
      },
    };
    renderClosures([studyClosure('Electron recovery', { value: 0.95, closure: electronLedger })]);

    const table = within(await screen.findByRole('table', { name: 'Share of input' }));
    expect(table.getByRole('row', { name: /Oxygen uptake.*37.5%/ })).toBeVisible();
    expect(table.getByRole('row', { name: 'Unaccounted 5%' })).toBeVisible();
    expectShareTotal(screen.getByRole('table', { name: 'Share of input' }));
  });

  it('shows the ratio retained for a partial result and names its missing terms', async () => {
    const partial: ElementLedger = {
      ...carbonLedger,
      coverage: 'partial',
      missing_terms: ['carbon_dioxide', 'liquid_outflow'],
      terms: {
        glucose: carbonLedger.terms.glucose,
        ethanol: carbonLedger.terms.ethanol,
        biomass: carbonLedger.terms.biomass,
      },
      basis: { glucose: 'liquid', ethanol: 'broth', biomass: 'broth' },
      totals: {
        ...carbonLedger.totals,
        out_mol: 0,
        closure: 0.6833333333333333,
        closure_if_used: 0.6833333333333333,
        unaccounted_mol: 1.9,
        unaccounted_if_used_mol: 1.9,
      },
    };
    renderClosures([
      studyClosure('Carbon recovery', {
        outcome: 'missing',
        value: null,
        coverage: 'partial',
        reason: 'partial_coverage',
        withdrawal_source: 'samples',
        missing_terms: partial.missing_terms,
        operation_mode: 'continuous',
        closure: partial,
      }),
    ]);

    const card = within(await screen.findByRole('region', { name: /Carbon recovery/ }));
    expect(card.getByText('0.6833 mol/mol')).toBeVisible();
    expect(card.getByTitle('partial_coverage')).toHaveTextContent(
      'Required closure terms are missing'
    );
    expect(card.getByText('None withdrawn')).toBeVisible();
    expect(
      card.getByText('This partial result did not count carbon dioxide, liquid outflow.')
    ).toBeVisible();
    expect(card.getByText('A run with a continuous liquid outflow is not closed.')).toBeVisible();
  });

  it('shows the refused outcome, role and time with the element from the stored definition', async () => {
    renderClosures([
      studyClosure(
        'Nitrogen recovery',
        {
          outcome: 'ambiguous',
          value: null,
          coverage: null,
          closure: null,
          reason: 'run_fact_acquisition_ambiguous',
          role: 'run.volume',
          time_hours: 5,
        },
        {
          calculation: { method: 'closure:v1', parameters: { element: 'nitrogen' } },
        }
      ),
      studyClosure('Unknown element', {
        outcome: 'missing',
        value: null,
        coverage: null,
        closure: null,
        reason: 'no_volume_channel',
        role: 'volume',
        time_hours: null,
      }),
    ]);

    const nitrogen = within(
      await screen.findByRole('region', { name: /Nitrogen recovery · Nitrogen closure/ })
    );
    expect(nitrogen.getByText('Ambiguous')).toBeVisible();
    expect(nitrogen.getByText('Multiple acquisitions for run.volume at 5 h')).toBeVisible();
    const missing = within(screen.getByRole('region', { name: /Unknown element · Closure/ }));
    expect(missing.getByText('No value')).toBeVisible();
    expect(missing.getByText('No working volume was recorded for Volume')).toBeVisible();
    expect(screen.queryByText('Ratio withheld')).not.toBeInTheDocument();
  });

  it('names the species declared by the stored concentration input in a refusal', async () => {
    serveGlucoseCatalog();
    renderClosures([
      studyClosure(
        'Carbon recovery',
        {
          outcome: 'missing',
          value: null,
          coverage: null,
          reason: 'acquisition_none_eligible',
          role: 'species.0.concentration',
        },
        storedClosureInputs
      ),
    ]);

    expect(
      await screen.findByText('No acquisition matched this definition for Glucose · Concentration')
    ).toBeVisible();
  });

  it('keeps the signed unaccounted amount when the ratio is withheld', async () => {
    renderClosures([
      studyClosure('Carbon recovery', {
        outcome: 'missing',
        value: null,
        reason: 'too_little_consumed_to_judge',
        closure: {
          ...carbonLedger,
          terms: { glucose: terms({ start_mol: 6, end_mol: 6.1 }) },
          basis: { glucose: 'liquid' },
          totals: {
            ...carbonLedger.totals,
            out_mol: 0,
            accumulated_mol: 6.1,
            closure: null,
            closure_withheld: 'too_little_consumed_to_judge',
            unaccounted_mol: -0.1,
            closure_if_used: null,
            closure_if_used_withheld: 'too_little_consumed_to_judge',
            unaccounted_if_used_mol: -0.1,
          },
        },
      }),
    ]);

    const card = within(await screen.findByRole('region', { name: /Carbon recovery/ }));
    expect(card.getByText('Ratio withheld')).toBeVisible();
    expect(card.getByText('Too little was consumed to assess closure')).toBeVisible();
    expect(card.getByText('-0.1 mol C')).toBeVisible();
    expect(card.getByRole('row', { name: 'Unaccounted -1.6667%' })).toBeVisible();
    expectShareTotal(card.getByRole('table', { name: 'Share of input' }));
    expect(card.queryByText(/mol\/mol/)).not.toBeInTheDocument();
  });

  it('shows the mass inventory basis and amounts in grams', async () => {
    renderClosures([
      studyClosure('Broth recovery', {
        method: 'mass_closure:v1',
        value: 1.013157894736842,
        basis: 'g/g',
        volume_source: 'weight_over_density',
        withdrawal_source: 'samples',
        mass_closure: {
          start_hours: 0,
          end_hours: 10,
          start_mass_g: 1200,
          delivered_g: { feed: 360 },
          net_oxygen_uptake_g: 40,
          net_carbon_dioxide_release_g: 40,
          sampled_g: 20,
          removed_g: 0,
          measured_end_mass_g: 1520,
          calculated_end_mass_g: 1540,
          closure: 1.013157894736842,
          unaccounted_g: 20,
          volume_source: 'weight_over_density',
          withdrawal_source: 'samples',
          coverage: 'complete',
          missing_terms: [],
          missing_outflow_terms: [],
        },
      }),
    ]);

    const card = within(await screen.findByRole('region', { name: /Broth recovery/ }));
    expect(card.getByText('Inventory basis')).toBeVisible();
    expect(card.getByText('1.013 g/g')).toBeVisible();
    expect(card.getByText('+20 g')).toBeVisible();
    const massIn = within(card.getByRole('rowgroup', { name: 'Mass in' }));
    expect(massIn.getByRole('row', { name: /Start mass/ })).toHaveTextContent('1200 g');
    expect(massIn.getByRole('row', { name: /Delivered · feed/ })).toHaveTextContent('360 g');
    expect(massIn.getByRole('row', { name: /Oxygen uptake/ })).toHaveTextContent('40 g');
    const massOut = within(card.getByRole('rowgroup', { name: 'Mass out' }));
    expect(massOut.getByRole('row', { name: /Samples/ })).toHaveTextContent('20 g');
    expect(massOut.getByRole('row', { name: /Carbon dioxide release/ })).toHaveTextContent('40 g');
    expect(massOut.getByRole('row', { name: /Other mass removed/ })).toHaveTextContent('0 g');
    const endMass = within(card.getByRole('rowgroup', { name: 'End mass' }));
    expect(endMass.getByRole('row', { name: /Calculated end mass/ })).toHaveTextContent('1540 g');
    expect(endMass.getByRole('row', { name: /Measured end mass/ })).toHaveTextContent('1520 g95%');
    expect(endMass.getByRole('row', { name: 'Unaccounted 20 g 1.25%' })).toBeVisible();
    expectShareTotal(card.getByRole('table', { name: 'Mass ledger' }));
    expect(card.queryByText('Closure by shared time')).not.toBeInTheDocument();
  });

  it('explains unrecorded sampling only for the result with no sampling data', async () => {
    renderClosures([
      studyClosure('Unrecorded sampling', { closure: carbonLedger }),
      studyClosure('Recorded sampling', {
        withdrawal_source: 'channel',
        closure: {
          ...carbonLedger,
          withdrawal_source: 'channel',
          terms: { ...carbonLedger.terms, ethanol: terms({ end_mol: 3.3, withdrawn_mol: 0.3 }) },
          totals: { ...carbonLedger.totals, out_mol: 2.1, accumulated_mol: 3.8 },
        },
      }),
    ]);

    const sentence = 'No sampling data was supplied, so this closure excludes sample withdrawals.';
    const unrecorded = within(await screen.findByRole('region', { name: /Unrecorded sampling/ }));
    expect(unrecorded.getByText('Not supplied')).toBeVisible();
    expect(unrecorded.getByText(sentence)).toBeVisible();
    const recorded = within(screen.getByRole('region', { name: /Recorded sampling/ }));
    expect(recorded.getByText('Channel')).toBeVisible();
    expect(recorded.queryByText(sentence)).not.toBeInTheDocument();
    expect(within(recorded.getByRole('row', { name: /Ethanol/ })).getByText('5%')).toBeVisible();
  });

  it('plots a ratio unit and a reference line beyond the observed range and names refused inputs', async () => {
    serveGlucoseCatalog();
    renderClosures([
      studyClosure(
        'Carbon recovery',
        {
          closure: {
            ...carbonLedger,
            through_run: [
              { end_hours: 3, totals: { ...carbonLedger.totals, closure: 0.96 } },
              {
                end_hours: 6,
                totals: {
                  ...carbonLedger.totals,
                  closure: null,
                  closure_withheld: 'too_little_consumed_to_judge',
                },
              },
              {
                end_hours: 8,
                totals: {
                  reason: 'no_online_bracket',
                  channel: 'concentration',
                  time_hours: 8,
                  species: 'substrate_a',
                  segment_start_hours: null,
                  segment_end_hours: null,
                  run_id: null,
                  solution: null,
                  inoculation_event_count: null,
                  sources: [],
                  size_g: null,
                },
              },
              { end_hours: 10, totals: carbonLedger.totals },
            ],
          },
        },
        storedClosureInputs
      ),
    ]);

    expect(await screen.findByText('Closure by shared time')).toBeVisible();
    const chart = within(await screen.findByTestId('closure-chart'));
    expect(await chart.findByText('mol/mol')).toBeInTheDocument();
    expect(chart.getByText('1.0')).toBeInTheDocument();
    expect(
      screen.getByTestId('closure-chart').querySelector('path[stroke-dasharray]')
    ).toBeInTheDocument();
    expect(screen.getByText('3 h · 0.96 mol/mol')).toBeInTheDocument();
    expect(screen.getByText('6 h · Ratio withheld')).toBeInTheDocument();
    expect(
      await screen.findByText(
        '8 h · No online readings bracket the selected time for Glucose · Concentration'
      )
    ).toBeInTheDocument();
    expect(screen.getByText('10 h · 0.9833 mol/mol')).toBeInTheDocument();
  });
});
