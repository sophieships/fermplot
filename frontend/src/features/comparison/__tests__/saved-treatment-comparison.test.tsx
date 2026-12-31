import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { SeriesOption } from 'echarts';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import {
  frozenTreatments,
  GLUCOSE_PANEL,
  reviewedTreatments,
  TITER_PANEL,
  titerByMethod,
} from '@/__tests__/fixtures/treatment-comparison';
import { renderWithProviders } from '@/__tests__/test-utils';
import { ArtifactEvidence, PREVIEW_RENDER } from '@/features/artifacts/index';
import { lightChartTheme } from '@/lib/chart-theme';
import { renderStoredPayload } from '@/lib/render/render-artifact';
import type { TreatmentComparisonPayload } from '@/lib/validation/treatment-comparison.schema';
import CompareView from '../compare-view';
import {
  COMPARE,
  charted,
  METRICS,
  renderView,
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

const render = (payload: Record<string, unknown>) =>
  renderStoredPayload(
    payload,
    'Feed study',
    { ...PREVIEW_RENDER, theme: lightChartTheme() },
    'artifact-payload-1'
  );

async function openSaved(payload = frozenTreatments()) {
  const result = render(payload);
  if (!result.supported) throw new Error(result.reason);
  await renderWithProviders(
    <ArtifactEvidence rendering={result.rendering} render={PREVIEW_RENDER} />
  );
  return screen.findByRole('region', { name: 'Treatment summary' });
}

/** Every mark each chart was handed, without the colours and handlers around them. */
function marks() {
  return charted.options.map((option) =>
    (option as { series: SeriesOption[] }).series.map(({ id, name, data }) => ({ id, name, data }))
  );
}

const tableText = (table: HTMLElement) =>
  within(table)
    .getAllByRole('row')
    .map((row) => Array.from(row.children, (cell) => cell.textContent));

const exclusionText = (table: HTMLElement) =>
  within(table)
    .getAllByRole('listitem', { hidden: true })
    .map((item) => item.textContent)
    .join('\n');

/** The panel ids of `titerByMethod`, by probe number. */
function methodPanels(...probes: number[]) {
  return probes.map((probe) => String(probe - 1).padStart(64, '0'));
}

const overlayOfThree = { view: 'overlay', panel_ids: methodPanels(1, 2, 3) } as const;

/** The panel each of the last `count` charts draws, in chart order. */
const drawnPanels = (count: number) =>
  marks()
    .slice(-count)
    .map((series) => /[0-9a-f]{64}/.exec(JSON.stringify(series))?.[0]);

describe('a saved treatment comparison', () => {
  it('draws the charts and table Compare drew, without asking for the comparison again', async () => {
    const live = reviewedTreatments();
    serveCompare(api, () => live);
    const view = await renderView(
      <CompareView />,
      `runs=${live.request.run_ids.join(',')}&align=elapsed&group=treatment&metrics=product_concentration,glucose&cols=product_concentration:last,product_concentration:at_t:10`
    );
    const liveTable = await screen.findByRole('region', { name: 'Treatment summary' });
    await waitFor(() => expect(screen.getAllByTestId('echarts')).toHaveLength(2));
    const [drawn, rows] = [marks().slice(-2), tableText(liveTable)];
    expect(rows).toHaveLength(3);
    view.unmount();
    charted.options = [];
    expect(api.requestsTo('post', COMPARE)).toHaveLength(1);
    expect(api.requestsTo('post', METRICS)).toHaveLength(1);

    const saved = await openSaved();
    expect(tableText(saved)).toEqual(rows);
    await waitFor(() => expect(screen.getAllByTestId('echarts')).toHaveLength(2));
    expect(marks().slice(-2)).toEqual(drawn);
    expect(api.requestsTo('post', COMPARE)).toHaveLength(1);
    expect(api.requestsTo('post', METRICS)).toHaveLength(1);
  });

  it('cannot be edited', async () => {
    const table = await openSaved();
    expect(within(table).queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Add runs|Remove/ })).not.toBeInTheDocument();
  });

  it('keeps both metrics of a saved overlay', async () => {
    await openSaved(frozenTreatments(undefined, { view: 'overlay' }));
    const overlay = within(await screen.findByTestId('compare-overlay'));
    expect(overlay.getAllByTestId('overlay-metric-key')).toHaveLength(2);
    expect(overlay.getAllByRole('button')).toEqual([
      overlay.getByRole('button', { name: 'Export figure' }),
    ]);
  });

  it('shows no hour zero for a run without the event its hours count from', async () => {
    const saved = frozenTreatments() as TreatmentComparisonPayload;
    const [first, second] = saved.runs;
    const anchor_event_id = first.id;
    first.view = {
      ...first.view,
      frame: 'anchor_relative',
      anchor_event_id,
      anchor_event_type: 'induction',
      anchor_ts_utc: '2026-08-18T09:15:00Z',
    };
    saved.event_alignment = {
      rule: 'event_kind_occurrence',
      event_kind: 'induction',
      anchors: [
        {
          run_id: first.id,
          event_type: 'induction',
          status: 'found',
          event_id: anchor_event_id,
          event_ts_utc: '2026-08-18T09:15:00Z',
        },
        {
          run_id: second.id,
          event_type: 'induction',
          status: 'missing',
          event_id: null,
          event_ts_utc: null,
        },
      ],
    };
    await openSaved(saved);
    await userEvent.click(screen.getByText('Show data: Runs in each treatment'));
    const [, anchored, unanchored] = tableText(
      screen.getByRole('table', { name: 'Runs in each treatment' })
    );
    expect(anchored.at(-1)).toContain('09:15');
    expect(unanchored.at(-1)).not.toMatch(/\d/);
  });

  it('shows the reading, its own time or the reason for each run at a requested time', async () => {
    await openSaved();
    await userEvent.click(screen.getByText('Show data: Readings at requested times'));
    const table = screen.getByRole('table', { name: 'Readings at requested times' });
    const [, first, , , , last] = tableText(table);
    expect(first).toEqual([
      'Product Concentration (g/L)',
      '10',
      'Control',
      expect.stringContaining('FP-510-R01'),
      '3.25 g/L',
      '9.75',
      '',
    ]);
    expect(last).toEqual([
      'Product Concentration (g/L)',
      '10',
      'High feed',
      expect.stringContaining('FP-510-R05'),
      expect.not.stringMatching(/\d/),
      '16.5',
      expect.stringContaining('Nearest value too far'),
    ]);
  });

  it('names the excluded runs beside the result and in the values behind it', async () => {
    const table = await openSaved();
    expect(within(table).getByText(/excluded from some treatment results/)).toHaveTextContent(
      '1 run excluded'
    );
    expect(within(table).getByText(/Glucose/)).toHaveTextContent(
      'Glucose (g/L) · High feed · whole series: FP-510-R05 (No usable readings)'
    );
    await userEvent.click(screen.getByText('Show data: Run values behind the summary'));
    const inputs = screen.getByRole('table', { name: 'Run values behind the summary' });
    expect(
      tableText(inputs).filter(([metric, , run]) => /Glucose/.test(metric!) && /R05/.test(run!))
    ).toEqual([
      expect.arrayContaining(['High feed', expect.stringContaining('No usable readings')]),
    ]);
  });

  it('identifies the source file behind a run value', async () => {
    await openSaved();
    await userEvent.click(screen.getByText('Show data: Run values behind the summary'));
    const inputs = screen.getByRole('table', { name: 'Run values behind the summary' });
    await userEvent.click(
      within(inputs).getAllByRole('button', { name: 'Provenance for FP-510-R01' })[0]
    );
    expect(within(inputs).getByText('Source checksum').nextSibling).toHaveTextContent(
      'd'.repeat(64)
    );
  });

  it('states that the individual run lines are not stored, and what it was computed from', async () => {
    await openSaved();
    const provenance = screen.getByRole('region', { name: 'Provenance' });
    expect(provenance).toHaveTextContent('Individual run lines are not stored');
    expect(provenance).toHaveTextContent('5 runs in 2 treatments');
    expect(provenance).toHaveTextContent('b'.repeat(64));
  });

  it('draws only the charts that were on screen, and keeps the rest in its data', async () => {
    await openSaved(
      frozenTreatments(undefined, { view: 'overlay', panel_ids: [GLUCOSE_PANEL], spread: 'range' })
    );
    expect(await screen.findByTestId('compare-overlay')).toHaveTextContent('Glucose');
    expect(screen.getByTestId('compare-overlay')).not.toHaveTextContent('Product Concentration');
    expect(screen.getByTestId('treatment-strip')).toHaveTextContent('Run mean · Range of runs');
    await userEvent.click(screen.getByText('Show data: Run values behind the summary'));
    expect(
      within(screen.getByRole('table', { name: 'Run values behind the summary' })).getAllByText(
        'Not drawn'
      )
    ).toHaveLength(5);
  });

  it.each([
    [
      'metrics',
      reviewedTreatments(),
      [GLUCOSE_PANEL, TITER_PANEL],
      ['Glucose', 'Product Concentration'],
    ],
    [
      'charts of one metric',
      titerByMethod(3),
      methodPanels(3, 1),
      ['Product Concentration · probe 3', 'Product Concentration · probe 1'],
    ],
  ])('keeps the saved order of %s and names each chart', async (_, live, panel_ids, names) => {
    await openSaved(frozenTreatments(live, { panel_ids }));
    await waitFor(() => expect(screen.getAllByTestId('echarts')).toHaveLength(2));
    expect(drawnPanels(2)).toEqual(panel_ids);
    expect(
      screen
        .getAllByRole('img', { name: /Run means for/ })
        .map((chart) => chart.getAttribute('aria-label')!.split(':')[0])
    ).toEqual(names);
  });

  it('draws a saved chart whose unit the table leaves out', async () => {
    const live = titerByMethod(3);
    live.treatment_grids![0].panel.unit_symbol = 'mg/L';
    const panel_ids = methodPanels(2, 1);
    const table = await openSaved(frozenTreatments(live, { panel_ids }));
    await waitFor(() => expect(screen.getAllByTestId('echarts')).toHaveLength(2));
    expect(drawnPanels(2)).toEqual(panel_ids);
    expect(screen.getByRole('img', { name: /^Product Concentration .*· probe 1:/ })).toBeVisible();
    expect(within(table).getAllByRole('columnheader', { name: /^Final/ })).toHaveLength(2);
  });

  it.each([
    [[2], '1 metric'],
    [[2, 1], '2 metrics'],
  ])(
    'names the methods Overlay drew and keeps every reviewed column and exclusion for probes %j',
    async (probes, count) => {
      const drawnNames = async () =>
        (await screen.findAllByTestId('overlay-metric-key')).map(({ textContent }) => textContent);
      const live = titerByMethod(3);
      const last = live.treatment_series!.at(-1)!;
      last.excluded_runs = [{ run_id: last.run_ids.pop()!, reason: 'no_readings' }];
      serveCompare(api, () => live);
      const view = await renderView(
        <CompareView />,
        `runs=${live.request.run_ids.join(',')}&align=elapsed&group=treatment&metrics=product_concentration&cols=product_concentration:last&view=overlay`
      );
      const liveTable = await screen.findByRole('region', { name: 'Treatment summary' });
      const reviewed = [tableText(liveTable), exclusionText(liveTable)];
      expect(reviewed[0][0].slice(2)).toEqual(
        [1, 2, 3].map(
          (probe) => `Final Product Concentration · probe ${probe} · Elapsed hours (g/L)`
        )
      );
      expect(reviewed[1]).toContain('probe 3');
      expect(await drawnNames()).toEqual([
        'Product Concentration · probe 1',
        'Product Concentration · probe 2',
      ]);
      view.unmount();

      const saved = await openSaved(
        frozenTreatments(live, {
          view: 'overlay',
          panel_ids: methodPanels(...probes),
          summary_columns: [{ metric_code: 'product_concentration', aggregation: 'last' }],
        })
      );
      expect([tableText(saved), exclusionText(saved)]).toEqual(reviewed);
      expect(await drawnNames()).toEqual(
        probes.map((probe) => `Product Concentration · probe ${probe}`)
      );
      const overlay = screen.getByTestId('compare-overlay');
      expect(overlay).toHaveTextContent(`· ${count}Product`);
      expect(
        within(overlay).getByRole('img', { name: new RegExp(`^${count} for 2 treatments`) })
      ).toBeVisible();
    }
  );

  it('marks a comparison that includes invalidated data', async () => {
    await openSaved({ ...frozenTreatments(), quality_filter: ['good', 'suspect', 'bad'] });
    expect(screen.getByText('Invalidated data is included in these results.')).toBeVisible();
  });

  it.each([
    [
      'a line shorter than its times',
      (payload: ReturnType<typeof reviewedTreatments>) => payload.treatment_series![0].mean.pop(),
    ],
    [
      'no lines for a chart it shows',
      (payload: ReturnType<typeof reviewedTreatments>) => {
        payload.treatment_series = payload.treatment_series!.filter(
          ({ panel_id }) => panel_id !== GLUCOSE_PANEL
        );
      },
    ],
    [
      'no run values',
      (_: unknown, saved: Record<string, unknown>) => void delete saved.summary_inputs,
    ],
    [
      'more charts than Overlay draws',
      (_: unknown, saved: Record<string, unknown>) =>
        void Object.assign(saved, frozenTreatments(titerByMethod(3), overlayOfThree)),
    ],
  ])('refuses evidence with %s instead of drawing part of it', (_, damage) => {
    const live = reviewedTreatments();
    damage(live, {});
    const saved = frozenTreatments(live);
    damage(live, saved);
    expect(render(saved).supported).toBe(false);
  });
});
