import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub } from '@/__tests__/fetch-stub';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import CompareView from '../compare-view';
import {
  COMPARE,
  comparison,
  RUN_A,
  RUN_B,
  renderView,
  series,
  stubCompareApi,
} from './compare-view-fixtures';

vi.mock(
  'echarts-for-react/lib/core',
  async () => (await import('./compare-view-fixtures')).mockCompareChart
);

let api: ApiFetchStub;

beforeEach(() => {
  api = stubCompareApi();
});

describe('the cohort summary, panels and presets', () => {
  it('sorts on a numeric header, and says which way in aria-sort', async () => {
    const user = userEvent.setup();
    api.on(
      'post',
      COMPARE,
      comparison([
        series(RUN_A),
        series(RUN_B, {
          values: [1, 9],
          summary: { last: 9, min: 1, max: 9, mean: 5, last_tie_count: 1 },
        }),
      ])
    );
    await renderView(<CompareView />);
    const table = await screen.findByTestId('cohort-summary-table');
    const order = () =>
      within(table)
        .getAllByRole('row')
        .slice(1)
        .map((row) => within(row).getAllByRole('cell')[0].textContent);

    expect(order()).toEqual(['run_a', 'run_b']);
    const header = within(table).getByRole('columnheader', { name: /Product Concentration/ });
    expect(header).toHaveTextContent('Final Product Concentration (g/L)');
    expect(header).not.toHaveAttribute('aria-sort');

    await user.click(within(header).getByRole('button', { name: /Product Concentration/ }));

    expect(order()).toEqual(['run_b', 'run_a']);
    expect(header).toHaveAttribute('aria-sort', 'descending');

    await user.click(within(header).getByRole('button', { name: /Product Concentration/ }));

    expect(order()).toEqual(['run_a', 'run_b']);
    expect(header).toHaveAttribute('aria-sort', 'ascending');
  });

  it('reports retained counts and shows server means for reduced charts', async () => {
    api.on(
      'post',
      COMPARE,
      comparison([
        series(RUN_A, {
          original_point_count: 5214,
          downsampled: true,
          summary: { last: 4, min: 1, max: 4, mean: 2, last_tie_count: 1 },
        }),
        series(RUN_B, {
          original_point_count: 5180,
          downsampled: true,
          summary: { last: 4, min: 1, max: 4, mean: 3, last_tie_count: 1 },
        }),
      ])
    );
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&cols=product_concentration:mean`);
    const table = await screen.findByTestId('cohort-summary-table');

    expect(within(table).getByText('5,214')).toBeInTheDocument();
    expect(within(table).getByText('5,180')).toBeInTheDocument();
    expect(within(table).getByRole('cell', { name: /^2(?:\.0+)?$/ })).toBeVisible();
    expect(within(table).getByRole('cell', { name: /^3(?:\.0+)?$/ })).toBeVisible();
    expect(screen.getByTestId('metric-panel')).toHaveTextContent('4 of 10,394 points shown');
  });

  it.each([{ failed: [RUN_B] }])(
    'reports failed runs $failed in the banner, legend and summary',
    async ({ failed }) => {
      const runIds = [RUN_A, ...failed];
      api.on('post', COMPARE, comparison([series(RUN_A)], runIds));
      await renderView(<CompareView />, `runs=${runIds.join(',')}`);

      const banner = await screen.findByTestId('failed-run-banner');
      expect(banner).toHaveTextContent(
        `${failed.map((id) => `run_${id[0]}`).join(', ')} did not load.`
      );
      expect(banner).toHaveTextContent(`1 of ${runIds.length} runs are plotted`);
      expect(
        within(banner).getByRole('button', {
          name: failed.length === 1 ? 'Retry run' : 'Retry runs',
        })
      ).toBeEnabled();
      const chips = within(screen.getByTestId('cohort-strip')).getAllByTestId('cohort-chip');
      for (const id of failed) {
        expect(chips.find((chip) => chip.dataset.runId === id)).toHaveAttribute(
          'data-failed',
          'true'
        );
      }
      expect(
        within(screen.getByTestId('cohort-summary-table')).getAllByText('not loaded')
      ).toHaveLength(failed.length);
    }
  );

  it('splits a run with a different stored unit into its own panel when asked', async () => {
    const user = userEvent.setup();
    api.on(
      'post',
      COMPARE,
      comparison([
        series(RUN_A),
        series(RUN_B, {
          unit: 'mg/L',
          descriptor: fixtureDescriptor(RUN_B, { unit_symbol: 'mg/L' }),
        }),
      ])
    );
    await renderView(<CompareView />);
    await screen.findByTestId('metric-panel');

    await user.click(screen.getByRole('radio', { name: 'Split panels' }));

    await waitFor(() => expect(screen.getAllByTestId('metric-panel')).toHaveLength(2));
    expect(screen.getByRole('radio', { name: 'Split panels' })).toHaveAttribute(
      'aria-checked',
      'true'
    );
  });
});
