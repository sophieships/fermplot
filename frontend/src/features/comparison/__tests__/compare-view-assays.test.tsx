import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import CompareView from '../compare-view';
import { assaySeries } from './compare-assay-fixtures';
import {
  comparison,
  fakeTimerUser,
  mockCompareRuns,
  RUN_A,
  RUN_B,
  renderView,
  series,
  setupCompareView,
} from './compare-view-fixtures';

vi.mock(
  '@/lib/api/endpoints/runs',
  async () => (await import('./compare-view-fixtures')).mockCompareRuns
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  async () => (await import('./compare-view-fixtures')).mockCompareMetrics
);
vi.mock(
  '@/providers/auth-provider',
  async () => (await import('./compare-view-fixtures')).mockCompareAuth
);
vi.mock(
  'echarts-for-react/lib/core',
  async () => (await import('./compare-view-fixtures')).mockCompareChart
);

const methanol = assaySeries();
const glycerol = assaySeries(RUN_A, {
  variable_name: 'glycerol_conc',
  variable_display_name: 'Glycerol',
  series_id: 'glycerol-assay',
});
const metrics = [methanol, glycerol].map((entry) => ({
  variable_name: entry.variable_name,
  variable_display_name: entry.variable_display_name,
  units: ['g/L'],
  run_ids: [RUN_A, RUN_B],
  measurement_category: 'offline_assay' as const,
}));

describe('Compare assay metrics', () => {
  setupCompareView();

  it('enables Metabolites and plots Methanol and Glycerol from assays', async () => {
    const user = fakeTimerUser();
    mockCompareRuns.runsAPI.compare.mockResolvedValue({
      ...comparison([]),
      metrics,
      assay_series: [methanol, glycerol],
    });
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&align=elapsed`);
    const metabolites = () => screen.getByRole('radio', { name: 'Metabolites' });
    await waitFor(() => expect(metabolites()).toBeEnabled());
    await user.click(metabolites());
    const grid = await screen.findByTestId('cohort-panel-grid');
    expect(await within(grid).findByText('Methanol')).toBeVisible();
    expect(await within(grid).findByText('Glycerol')).toBeVisible();
    const summary = screen.getByRole('region', { name: 'Cohort summary' });
    expect(within(summary).getByRole('columnheader', { name: /Final Methanol/ })).toBeVisible();
    expect(within(summary).getByRole('row', { name: /run_a.*6.*6/ })).toBeVisible();
  });

  it('names the run with unplaceable samples under induction alignment', async () => {
    const missing = assaySeries(RUN_B);
    mockCompareRuns.runsAPI.compare.mockResolvedValue({
      ...comparison([]),
      metrics,
      assay_series: [methanol],
      missing_series: [
        {
          run_id: RUN_B,
          variable_name: missing.variable_name,
          descriptor: missing.descriptor,
          reason: 'missing_absolute_timestamps',
        },
      ],
    });
    await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&align=induction&metrics=methanol_conc`
    );
    expect(
      await screen.findByText(
        'run_b: 1 series has samples with no absolute timestamp, so it is left off this axis.'
      )
    ).toBeVisible();
  });

  it('withholds each summary aggregation when a run has a channel and an assay for the metric', async () => {
    mockCompareRuns.runsAPI.compare.mockResolvedValue({
      ...comparison([
        series(RUN_A, { variable_name: 'methanol_conc', variable_display_name: 'Methanol' }),
      ]),
      metrics,
      assay_series: [methanol],
    });
    await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&align=elapsed&metrics=methanol_conc&cols=methanol_conc:last,methanol_conc:min,methanol_conc:max,methanol_conc:mean`
    );
    const grid = await screen.findByTestId('cohort-panel-grid');
    expect(within(grid).getByText('Methanol · assay')).toBeVisible();
    const summary = screen.getByRole('region', { name: 'Cohort summary' });
    expect(within(summary).getAllByText('2 series · withheld')).toHaveLength(4);
  });
});
