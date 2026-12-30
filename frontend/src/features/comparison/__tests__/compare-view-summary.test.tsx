import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub } from '@/__tests__/fetch-stub';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import CompareView from '../compare-view';
import { assaySeries } from './compare-assay-fixtures';
import {
  COMPARE,
  comparison,
  RUN_A,
  RUN_B,
  renderView,
  series,
  serveCompare,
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

type AtTimeResults = NonNullable<RunComparisonResponse['at_time_results']>;

function atFiveHours(run_id: string, unit: string, value: number | null): AtTimeResults[number] {
  return {
    run_id,
    metric_code: 'product_concentration',
    requested_hours: 5,
    series_count: 1,
    acquisition_id: null,
    unit,
    value,
    observation_hours: null,
    distance_hours: null,
    tie_count: 1,
    reason: value === null ? 'out_of_tolerance' : null,
  };
}

describe('the cohort summary, panels and presets', () => {
  it.each([
    { occurrence: 'first', label: 'Induction or production start', event: 'induction' },
    {
      occurrence: 'second',
      label: 'Second induction or production start',
      event: 'second induction',
    },
    {
      occurrence: 11,
      label: 'Eleventh induction or production start',
      event: 'occurrence 11 of induction',
    },
  ] as const)('names $event as the clock of at-time columns', async ({ event, ...anchor }) => {
    const user = userEvent.setup();
    serveCompare(api, (request) => ({
      ...comparison([series(RUN_A)]),
      event_alignment:
        request.event_anchor_kind === 'induction'
          ? { rule: 'event_kind_occurrence', event_kind: 'induction', anchors: [], ...anchor }
          : null,
    }));
    const cols = 'cols=product_concentration:at_t:48';
    const aligned = await renderView(<CompareView />, `runs=${RUN_A}&align=induction&${cols}`);

    expect(
      await screen.findByRole('columnheader', { name: new RegExp(` 48 h after ${event} `) })
    ).toBeVisible();
    async function openPicker() {
      const summary = await screen.findByRole('region', { name: 'Cohort summary' });
      await user.click(within(summary).getByRole('button', { name: 'Add column' }));
      const picker = within(screen.getByRole('dialog'));
      await user.click(picker.getByRole('button', { name: /Product Concentration/i }));
      return picker;
    }
    const picker = await openPicker();
    expect(picker.getByRole('spinbutton', { name: `Hours after ${event}` })).toBeVisible();
    expect(picker.getByText(`after ${event}`)).toBeVisible();
    aligned.unmount();

    await renderView(<CompareView />, `runs=${RUN_A}&align=elapsed&${cols}`);
    expect(await screen.findByRole('columnheader', { name: / at 48 h / })).toBeVisible();
    expect((await openPicker()).getByRole('spinbutton', { name: 'Elapsed hours' })).toBeVisible();
  });

  it('keeps the at-time reasons when alignment leaves out every series', async () => {
    const { metrics } = comparison([series(RUN_A)]);
    serveCompare(api, (request) => ({
      ...comparison([], [RUN_A, RUN_B]),
      metrics,
      missing_series: [RUN_A, RUN_B].map((run_id) => ({
        run_id,
        variable_name: 'product_concentration',
        descriptor: fixtureDescriptor(run_id),
        reason: 'missing_absolute_timestamps' as const,
      })),
      at_time_results: request.at_times?.flatMap((column) =>
        [RUN_A, RUN_B].map((run_id) => ({
          ...column,
          run_id,
          series_count: 1,
          acquisition_id: null,
          unit: 'g/L',
          value: null,
          observation_hours: null,
          distance_hours: null,
          tie_count: 0,
          reason: 'missing_absolute_timestamps' as const,
        }))
      ),
    }));
    await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&align=induction&cols=product_concentration:at_t:48`
    );

    const summary = await screen.findByRole('region', { name: 'Cohort summary' });
    expect(within(summary).getAllByRole('cell', { name: 'No timestamp' })).toHaveLength(2);
    expect(screen.queryByTestId('cohort-panel-grid')).toBeNull();
  });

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

  it.each([
    {
      units: ['g/L', 'mg/L'],
      search: '&units=warn',
      suffix: '',
      cells: ['0.5 g/L', '500 mg/L'],
    },
    {
      units: ['mg/L', 'g/L'],
      search: '&units=warn',
      suffix: '',
      cells: ['500 mg/L', '0.5 g/L'],
    },
    { units: ['g/L', 'g/L'], search: '&units=warn', suffix: ' (g/L)', cells: ['0.5', '0.5'] },
    { units: ['g/L', 'mg/L'], search: '', suffix: ' (g/L)', cells: ['0.5', 'mg/L'] },
  ])('summarises runs in $units with "$search"', async ({ units, search, suffix, cells }) => {
    const entries = [RUN_A, RUN_B].map((id, index) => {
      const unit = units[index];
      const value = unit === 'g/L' ? 0.5 : 500;
      return series(id, {
        unit,
        descriptor: fixtureDescriptor(id, { unit_symbol: unit }),
        summary: { last: value, min: value, max: value, mean: value, last_tie_count: 1 },
      });
    });
    api.on('post', COMPARE, {
      ...comparison(entries),
      at_time_results: entries.map(({ run_id, unit, summary }) =>
        atFiveHours(run_id, unit ?? '', summary?.last ?? null)
      ),
    });
    const aggregations = ['last', 'min', 'max', 'mean', 'at_t:5'];
    const cols = aggregations.map((name) => `product_concentration:${name}`).join(',');
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&cols=${cols}${search}`);
    const table = await screen.findByTestId('cohort-summary-table');

    const headers = within(table).getAllByRole('columnheader').slice(-aggregations.length);
    expect(headers.map((header) => header.textContent)).toEqual([
      ...['Final', 'Min', 'Max', 'Mean'].map((label) => `${label} Product Concentration${suffix}`),
      `Product Concentration at 5 h${suffix}`,
    ]);
    const rows = within(table).getAllByRole('row').slice(1);
    expect(
      rows.map((row) =>
        within(row)
          .getAllByRole('cell')
          .slice(-aggregations.length)
          .map((cell) => cell.textContent)
      )
    ).toEqual(cells.map((cell) => aggregations.map(() => cell)));
  });

  it.each([
    { search: '&units=warn', header: 'Product Concentration at 5 h', value: '0.5 g/L' },
    { search: '', header: 'Product Concentration at 5 h (g/L)', value: '0.5' },
  ])('keeps the reason of an empty at-time cell in another unit with "$search"', async (row) => {
    api.on('post', COMPARE, {
      ...comparison([
        series(RUN_A),
        series(RUN_B, {
          unit: 'mg/L',
          descriptor: fixtureDescriptor(RUN_B, { unit_symbol: 'mg/L' }),
        }),
      ]),
      at_time_results: [atFiveHours(RUN_A, 'g/L', 0.5), atFiveHours(RUN_B, 'mg/L', null)],
    });
    await renderView(
      <CompareView />,
      `runs=${RUN_A},${RUN_B}&cols=product_concentration:at_t:5${row.search}`
    );
    const table = await screen.findByTestId('cohort-summary-table');

    expect(within(table).getAllByRole('columnheader').at(-1)?.textContent).toBe(row.header);
    expect(within(table).getByRole('cell', { name: row.value })).toBeVisible();
    expect(within(table).getByRole('cell', { name: 'Nearest value too far' })).toBeVisible();
  });

  it('leaves the unit out of the header when an assay in another unit comes first', async () => {
    const name = 'Product Concentration (g/L)';
    const assay = assaySeries(RUN_A);
    api.on('post', COMPARE, {
      ...comparison([series(RUN_B, { variable_display_name: name })]),
      assay_series: [
        {
          ...assay,
          variable_name: 'product_concentration',
          variable_display_name: name,
          unit: 'mg/L',
          descriptor: { ...assay.descriptor, unit_symbol: 'mg/L' },
          summary: { last: 500, min: 500, max: 500, mean: 500, last_tie_count: 1 },
        },
      ],
    });
    await renderView(<CompareView />, `runs=${RUN_A},${RUN_B}&units=warn`);
    const table = await screen.findByTestId('cohort-summary-table');

    expect(within(table).getAllByRole('columnheader').at(-1)?.textContent).toBe(
      'Final Product Concentration'
    );
    expect(within(table).getByRole('cell', { name: '500 mg/L' })).toBeVisible();
  });
});
