import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { CustomSeriesOption, LineSeriesOption, ScatterSeriesOption } from 'echarts/charts';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, refusal } from '@/__tests__/fetch-stub';
import { titerByMethod } from '@/__tests__/fixtures/treatment-comparison';
import { decodeComparison } from '@/lib/api/endpoints/run-series';
import CompareView from '../compare-view';
import { assaySeries } from './compare-assay-fixtures';
import {
  charted,
  compared,
  fakeTimerUser,
  RUN_A,
  RUN_B,
  renderView,
  series,
  serveCompare,
  serveTreatments,
  settleChart,
  stubCompareApi,
  treatmentCohort,
} from './compare-view-fixtures';

vi.mock(
  'echarts-for-react/lib/core',
  async () => (await import('./compare-view-fixtures')).mockCompareChart
);

let api: ApiFetchStub;

beforeEach(() => {
  api = stubCompareApi();
});

const TREATMENTS = '/api/experiments/{experiment_id}/treatments';

describe('Compare treatment mean lines', () => {
  function plotted() {
    const option = charted.options.at(-1) as {
      series: (CustomSeriesOption | LineSeriesOption | ScatterSeriesOption)[];
    };
    return {
      means: option.series.filter((entry) => entry.type === 'line' && !entry.silent),
      bands: option.series.filter((entry) => entry.type === 'custom'),
      members: option.series.filter(
        (entry): entry is LineSeriesOption => entry.type === 'line' && !!entry.silent
      ),
    };
  }

  it('draws four means with SD bands and four summary rows for FP-510', async () => {
    const { search } = serveTreatments(api, [3, 3, 3, 3]);
    await renderView(<CompareView />, search);
    const strip = await screen.findByTestId('treatment-strip');
    expect(within(strip).getAllByText('n = 3')).toHaveLength(4);
    expect(strip).toHaveTextContent('Run mean ± 1 SD');
    await screen.findByTestId('echarts');
    expect(plotted().means).toHaveLength(4);
    expect(plotted().bands).toHaveLength(4);
    expect(plotted().bands[0].data).toContainEqual([12, 4.6, 5.4]);
    const summary = await screen.findByRole('region', { name: 'Treatment summary' });
    expect(within(summary).getAllByRole('row', { name: /Setpoint \d 3/ })).toHaveLength(4);
    expect(compared(api)).toContainEqual(
      expect.objectContaining({ group_by: 'treatment', max_points_per_series: 300 })
    );
  });

  it('adds and removes a summary column', async () => {
    const { search } = serveTreatments(api, [3, 1]);
    await renderView(<CompareView />, search);
    const summary = within(await screen.findByRole('region', { name: 'Treatment summary' }));
    await userEvent.click(summary.getByRole('button', { name: 'Add column' }));
    const picker = within(screen.getByRole('dialog'));
    await userEvent.click(picker.getByRole('button', { name: /Product Concentration/ }));
    await userEvent.click(picker.getByRole('button', { name: /^max$/i }));
    expect(
      await summary.findByRole('columnheader', { name: /^Max Product Concentration/ })
    ).toBeVisible();
    await userEvent.click(
      summary.getByRole('button', { name: /^Remove Max Product Concentration/ })
    );
    await waitFor(() =>
      expect(summary.queryByRole('columnheader', { name: /^Max/ })).not.toBeInTheDocument()
    );
  });

  it('plots all 48 runs after one page confirms the selection, without a second plot request', async () => {
    fakeTimerUser();
    const { respond, search } = treatmentCohort([12, 12, 12, 12]);
    const nextPage = Promise.withResolvers<void>();
    let pages = 0;
    serveCompare(api, async (request) => {
      if (request.group_by !== 'treatment' && ++pages > 1) await nextPage.promise;
      return respond(request);
    });
    await renderView(<CompareView />, search);
    try {
      await screen.findByTestId('echarts');
      expect(plotted().means).toHaveLength(4);
      expect(compared(api)).toHaveLength(3);
      expect(compared(api).at(-1)?.run_ids).toHaveLength(48);
    } finally {
      nextPage.resolve();
    }
    await waitFor(() => expect(pages).toBe(4));
    await settleChart();
    expect(compared(api)).toHaveLength(5);
  });

  it('keeps the completed plot when the second page of metrics fails and retries', async () => {
    const user = fakeTimerUser();
    const { respond, search } = treatmentCohort([7, 6]);
    const secondPage = Promise.withResolvers<never>();
    let pages = 0;
    serveCompare(api, (request) => {
      if (request.group_by !== 'treatment' && ++pages === 2) return secondPage.promise;
      return respond(request);
    });
    await renderView(<CompareView />, search);
    const chart = await screen.findByTestId('echarts');
    secondPage.reject(new TypeError('Failed to fetch'));

    const notice = await screen.findByTestId('comparison-refresh-error');
    expect(chart).toBeInTheDocument();
    await user.click(within(notice).getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(pages).toBe(4));
    await settleChart();
    expect(notice).not.toBeInTheDocument();
    expect(chart).toBeInTheDocument();
    expect(compared(api)).toHaveLength(5);
  });

  it('plots FP-101 as nine treatments and requests its 28 members on demand', async () => {
    const user = fakeTimerUser();
    const { grouped, respond, search } = treatmentCohort([4, 4, 4, 4, 4, 2, 2, 2, 2]);
    grouped.series = grouped.runs.map(({ id }) =>
      series(id, {
        descriptor: { ...series(id).descriptor, metric_id: RUN_A, unit_id: null },
      })
    );
    let active = 0;
    let peak = 0;
    serveCompare(api, async (request) => {
      active += 1;
      peak = Math.max(peak, active);
      await Promise.resolve();
      active -= 1;
      return respond(request);
    });
    await renderView(<CompareView />, search, 'technician');
    expect(
      within(await screen.findByTestId('treatment-strip')).getAllByTestId('cohort-chip')
    ).toHaveLength(9);
    expect(peak).toBeLessThanOrEqual(2);
    const requests = compared(api);
    expect(
      requests
        .filter(({ group_by }) => group_by !== 'treatment')
        .map(({ run_ids }) => run_ids.length)
    ).toEqual([12, 12, 4]);
    expect(requests.at(-1)).toMatchObject({ group_by: 'treatment' });
    expect(requests.at(-1)?.run_ids).toHaveLength(28);
    expect(requests.at(-1)?.include_members).toBeFalsy();
    expect(plotted().means).toHaveLength(9);
    expect(plotted().bands).toHaveLength(9);
    expect(plotted().members).toHaveLength(0);
    const toggle = screen.getByRole('checkbox', { name: 'Individual runs' });
    const chart = await screen.findByTestId('echarts');
    await user.click(toggle);
    await waitFor(() => expect(plotted().members).toHaveLength(28));
    expect(chart).toBeInTheDocument();
    expect(compared(api).at(-1)).toMatchObject({
      group_by: 'treatment',
      include_members: true,
    });
    await user.click(toggle);
    await settleChart();
    expect(plotted().members).toHaveLength(0);
    await user.click(toggle);
    expect(plotted().members).toHaveLength(28);
    expect(compared(api)).toHaveLength(5);
    const perRun = screen.getByRole('radio', { name: 'Per run' });
    expect(perRun).toBeDisabled();
    expect(perRun).toHaveAccessibleDescription('Per run and Clock time accept up to 12 runs.');
    await user.click(screen.getByRole('combobox', { name: 'Time alignment' }));
    expect(screen.getByRole('option', { name: 'Clock time' })).toHaveAttribute(
      'aria-disabled',
      'true'
    );
  });

  it.each(['grid', 'overlay'])(
    'switches %s bands and toggles only contributing assay runs',
    async (view) => {
      const { grouped, search } = serveTreatments(api, [4], { withAssay: true });
      const line = grouped.treatment_series!.find(({ panel_id }) => panel_id === 'glucose')!;
      line.min[0] = 3.64;
      line.max[0] = 4.36;
      grouped.assay_series = grouped.runs.map(({ id }) => {
        const assay = assaySeries(id);
        return {
          ...assay,
          variable_name: 'glucose',
          descriptor: { ...assay.descriptor, metric_id: RUN_B, unit_id: null },
        };
      });
      const wrongMethod = grouped.assay_series[0];
      grouped.assay_series.push({
        ...wrongMethod,
        descriptor: { ...wrongMethod.descriptor, method: 'other' },
      });
      await renderView(
        <CompareView />,
        `${search.split('&metrics=')[0]}&metrics=glucose&view=${view}`
      );
      await screen.findByTestId('echarts');
      expect(plotted().bands[0].data).toContainEqual([0, expect.closeTo(3.7), 4.5]);
      await userEvent.click(screen.getByRole('radio', { name: '95% CI' }));
      await screen.findByText('Run mean · 95% CI across runs');
      expect(plotted().bands[0].data).toContainEqual([
        0,
        expect.closeTo(3.106, 3),
        expect.closeTo(5.094, 3),
      ]);
      await userEvent.click(screen.getByRole('radio', { name: 'Range' }));
      await screen.findByText('Run mean · Range of runs');
      expect(plotted().bands[0].data).toContainEqual([0, 3.64, 4.36]);
      const toggle = screen.getByRole('checkbox', { name: 'Individual runs' });
      expect(toggle).not.toBeChecked();
      expect(plotted().members).toHaveLength(0);
      await userEvent.click(toggle);
      expect(plotted().members).toHaveLength(3);
      expect(plotted().means).toHaveLength(1);
      expect(plotted().members[0]).toMatchObject({
        data: [
          [0, 2],
          [24, 6],
        ],
        lineStyle: { width: 1 },
      });
      expect(plotted().members[0].lineStyle?.opacity).toBeLessThan(0.5);
      await userEvent.click(toggle);
      expect(plotted().members).toHaveLength(0);
      expect(plotted().bands).toHaveLength(1);
    }
  );

  it('labels a one-run treatment and refuses a shortened mean column', async () => {
    const { grouped, search } = serveTreatments(api, [1]);
    const [line] = grouped.treatment_series ?? [];
    expect(() =>
      decodeComparison({ ...grouped, treatment_series: [{ ...line, mean: [4.1] }] })
    ).toThrow('mean must contain 2 points');
    await renderView(<CompareView />, search);
    expect(within(await screen.findByTestId('treatment-strip')).getByText('n = 1')).toBeVisible();
    expect(screen.getByTestId('treatment-strip')).toHaveTextContent(
      'One run per treatment · Spread unavailable'
    );
    expect(plotted().means).toHaveLength(1);
    expect(plotted().bands).toHaveLength(0);
  });

  it.each([
    ['grid', 'Glucose', /Run means for 1 treatment/],
    ['overlay', 'Overlay — one axis group', /^1 metric for 1 treatment/],
  ])('names treatments in the %s panel count and plot label', async (view, heading, label) => {
    const { search } = serveTreatments(api, [3, 1], { withAssay: true });
    await renderView(
      <CompareView />,
      `${search.split('&metrics=')[0]}&metrics=glucose&view=${view}`
    );
    const panel = await screen.findByRole('region', { name: heading });
    expect(panel).toHaveTextContent('1 of 2 treatments');
    expect(within(panel).getByRole('img', { name: label })).toBeInTheDocument();
  });

  it('compares a cross-experiment reference and uses the confirmed home in Add runs', async () => {
    const { grouped, search } = serveTreatments(api, [1, 2], { withReference: true });
    api.on('get', TREATMENTS, {
      treatments: grouped.treatments ?? [],
      total: 2,
      limit: 200,
      offset: 0,
    });
    await renderView(<CompareView />, search.replace('&group=treatment', ''));
    await waitFor(() =>
      expect(compared(api)).toContainEqual(expect.objectContaining({ group_by: 'run' }))
    );
    const toggle = screen.getByRole('radio', { name: 'By treatment' });
    expect(toggle).toBeEnabled();
    await userEvent.click(toggle);
    const strip = within(await screen.findByTestId('treatment-strip'));
    expect(strip.getByText('n = 1')).toBeVisible();
    await userEvent.click(strip.getByRole('button', { name: 'Add runs' }));
    await waitFor(() =>
      expect(
        api.requestsTo('get', TREATMENTS).map(({ pathParams }) => pathParams.experiment_id)
      ).toContain('00000000-0000-4000-8000-0000000000cd')
    );
  });

  it('shows the server reason for an unrelated treatment cohort', async () => {
    const { respond, search } = treatmentCohort([1, 2], { withReference: true });
    const message = 'Each run must be a home or current reference run of one experiment.';
    serveCompare(api, (request) =>
      request.group_by === 'treatment'
        ? refusal(422, { code: 'comparison_treatment_experiments', message })
        : respond(request)
    );
    await renderView(<CompareView />, search);
    expect(await screen.findByRole('alert')).toHaveTextContent(message);
  });

  it('links a missing planned value and an unbound run to their assignment tabs', async () => {
    const { grouped, search } = serveTreatments(api, [2, 1, 1]);
    for (const run of grouped.runs) run.experiment_id = RUN_A;
    const [complete, incomplete, unbound] = grouped.treatments!;
    complete.factor_values = [
      {
        factor_name: 'Temperature',
        factor_id: RUN_B,
        factor_version_id: RUN_A,
        unit_id: null,
        unit_symbol: null,
        dimensionless: true,
        value_numeric: '37',
        value_categorical: null,
      },
    ];
    incomplete.kind = 'incomplete_planned_values';
    unbound.kind = 'no_binding';
    await renderView(<CompareView />, search);
    const reasons = within(await screen.findByRole('list', { name: 'Runs shown separately' }));
    expect(reasons.getByText('Setpoint 2 · No planned value for Temperature')).toBeVisible();
    expect(reasons.getByRole('link', { name: 'Set planned values' })).toHaveAttribute(
      'href',
      `/experiments/${RUN_A}?tab=conditions`
    );
    expect(reasons.getByText('Setpoint 3 · No planned unit assigned')).toBeVisible();
    expect(reasons.getByRole('link', { name: 'Assign run' })).toHaveAttribute(
      'href',
      `/experiments/${RUN_A}?tab=runs`
    );
  });

  it('shows two contributors for the missing assay and three for the channel in overlay', async () => {
    const { search } = serveTreatments(api, [3, 1], { withAssay: true });
    await renderView(<CompareView />, `${search}&view=overlay`);
    const overlay = await screen.findByTestId('compare-overlay');
    vi.spyOn(overlay, 'getBoundingClientRect').mockReturnValue(
      DOMRect.fromRect({ x: 0, y: 0, width: 400, height: 320 })
    );
    fireEvent.mouseMove(overlay, { clientX: 60, clientY: 120 });
    const card = within(await screen.findByTestId('metric-hover-card'));
    expect(card.getByText(/mean ± 1 SD, n = 2 of 3/)).toBeVisible();
    expect(card.getByText(/mean ± 1 SD, n = 3 of 3/)).toBeVisible();
    expect(card.getByText('n = 1 of 1')).toBeVisible();
    expect(card.getByText('n = 0 of 1')).toBeVisible();
    expect(plotted().bands).toHaveLength(2);
    expect(within(screen.getByTestId('treatment-strip')).getByText('n = 3')).toBeVisible();
  });
});

describe('Compare charts that share a metric', () => {
  const chartNames = () =>
    screen
      .getAllByRole('img', { name: /Run means for/ })
      .map((chart) => chart.getAttribute('aria-label')!.split(':')[0]);
  const overlayNames = () =>
    screen.getAllByTestId('overlay-metric-key').map(({ textContent }) => textContent);

  it('names each method and basis across split panels, Overlay, Grid and an edit', async () => {
    const user = userEvent.setup();
    const live = titerByMethod(3);
    live.metrics[0].variable_display_name = 'Product Concentration';
    [
      { method: 'HPLC', basis: 'broth' },
      { method: 'HPLC', basis: 'supernatant' },
      { method: 'ELISA', basis: 'broth', unit_symbol: 'mg/L' },
    ].forEach((identity, index) => Object.assign(live.treatment_grids![index].panel, identity));
    const [broth, supernatant, elisa] = [
      'Product Concentration · HPLC · broth',
      'Product Concentration · HPLC · supernatant',
      'Product Concentration · ELISA · broth',
    ];
    serveCompare(api, () => live);
    await renderView(
      <CompareView />,
      `runs=${live.request.run_ids.join(',')}&align=elapsed&group=treatment&metrics=product_concentration&cols=product_concentration:last,product_concentration:at_t:10`
    );
    const summary = within(await screen.findByRole('region', { name: 'Treatment summary' }));
    const headings = () =>
      summary
        .getAllByRole('columnheader')
        .slice(2)
        .map(({ textContent }) => textContent);
    await waitFor(() => expect(chartNames()).toEqual([broth, supernatant]));

    await user.click(screen.getByRole('radio', { name: 'Split panels' }));
    await waitFor(() => expect(chartNames()).toEqual([broth, supernatant, elisa]));
    const split = [
      `Final ${broth} · Elapsed hours (g/L)`,
      `Final ${supernatant} · Elapsed hours (g/L)`,
      `Final ${elisa} · Elapsed hours (mg/L)`,
      'Product Concentration at 10 h',
    ];
    expect(headings()).toEqual(split);

    await user.click(screen.getByRole('radio', { name: 'Overlay' }));
    const picker = within(
      await screen.findByRole('toolbar', { name: 'Overlay 2 metrics at most' })
    );
    expect(overlayNames()).toEqual([broth, supernatant]);
    await user.click(picker.getByRole('button', { name: `${broth} (g/L)` }));
    expect(overlayNames()).toEqual([supernatant]);
    expect(screen.getByRole('img', { name: /^1 metric for 2 treatments/ })).toBeVisible();
    await user.click(picker.getByRole('button', { name: `${elisa} (mg/L)` }));
    expect(overlayNames()).toEqual([supernatant, elisa]);
    expect(screen.getByRole('img', { name: /^2 metrics for 2 treatments/ })).toBeVisible();

    await user.click(screen.getByRole('radio', { name: 'Grid' }));
    expect(chartNames()).toEqual([broth, supernatant, elisa]);
    await user.click(summary.getByRole('button', { name: 'Remove Product Concentration at 10 h' }));
    await waitFor(() => expect(headings()).toEqual(split.slice(0, 3)));
    await waitFor(() => expect(chartNames()).toEqual([broth, supernatant, elisa]));
  });
});

describe('Compare treatment controls', () => {
  it('offers treatment exports and changes the spread in the panel table', async () => {
    const user = userEvent.setup();
    const { search } = serveTreatments(api, [3]);
    const view = await renderView(
      <CompareView />,
      `${search}&band=ci&cols=product_concentration:at_t:8`
    );
    await screen.findByTestId('cohort-panel-grid');
    expect(compared(api).at(-1)).toEqual(
      expect.objectContaining({
        group_by: 'treatment',
        at_times: [{ metric_code: 'product_concentration', requested_hours: 8 }],
      })
    );
    expect(screen.getByRole('button', { name: 'Copy link' })).toBeEnabled();
    await user.click(screen.getByRole('button', { name: /^Export$/ }));
    expect(screen.getByRole('menuitem', { name: 'CSV, treatment readings' })).toBeEnabled();
    expect(screen.getByRole('menuitem', { name: 'CSV, treatment summary' })).toBeEnabled();
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('radio', { name: 'Range' }));
    await waitFor(() =>
      expect(new URLSearchParams(view.router.state.location.searchStr).get('band')).toBe('range')
    );

    await user.click(screen.getByRole('button', { name: 'Product Concentration panel menu' }));
    const menu = within(await screen.findByRole('menu'));
    expect(menu.getByRole('menuitem', { name: 'Export PNG' })).toBeEnabled();
    expect(menu.getByRole('menuitem', { name: 'Export CSV, 1 treatment' })).toBeEnabled();
    await user.click(menu.getByRole('menuitem', { name: 'View as table' }));
    const table = await screen.findByRole('dialog', { name: /Bracketed linear interpolation/ });
    expect(
      within(table).getByRole('row', { name: /Setpoint 1.*3.*4.1.*3.70 to 4.50 · range/ })
    ).toBeVisible();
  });
});
