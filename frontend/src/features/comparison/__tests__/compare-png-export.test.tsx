import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
import {
  type ChartDouble,
  finishRendering,
  liveChart,
  rasterizedChart,
} from '@/__tests__/echarts-core-double';
import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import {
  comparison,
  RUN_A,
  RUN_B,
  renderView,
  series,
  serveCompare,
  serveTreatments,
  stubCompareApi,
} from './compare-view-fixtures';

vi.mock('echarts/core', async (importOriginal) => {
  const { format } = await importOriginal<typeof import('echarts/core')>();
  const { echartsCore } = await import('@/__tests__/echarts-core-double');
  return { ...echartsCore, format };
});

import CompareView from '../compare-view';

let api: ApiFetchStub;

beforeEach(() => {
  api = stubCompareApi();
});

function layers(chart: ChartDouble) {
  return (chart.getOption().series as Record<string, unknown>[]).map(
    ({ type, name, data, symbol }) => ({ type, name, data, symbol })
  );
}

/** The axes, and the hours of the event rules, that place a panel's layers. */
function placement(chart: ChartDouble) {
  const option = chart.getOption() as Record<
    'xAxis' | 'yAxis' | 'series',
    Record<string, unknown>[]
  >;
  const axis = ({ type, name, min, max }: Record<string, unknown>) => ({ type, name, min, max });
  return {
    x: axis(option.xAxis[0]),
    y: axis(option.yAxis[0]),
    rules: option.series.flatMap(({ markLine }) =>
      ((markLine as { data: { xAxis: number }[] } | undefined)?.data ?? []).map(
        ({ xAxis }) => xAxis
      )
    ),
  };
}

const ofType = (chart: ChartDouble, type: string) =>
  layers(chart).filter((layer) => layer.type === type);

async function openView(search?: string) {
  await renderView(<CompareView />, search);
  await screen.findByRole('img', { name: /^Product Concentration/ });
  await finishRendering();
}

async function exportPng(metric = 'Product Concentration') {
  const downloads = captureDownloads();
  await userEvent.click(screen.getByRole('button', { name: `${metric} panel menu` }));
  await userEvent.click(await screen.findByRole('menuitem', { name: 'Export PNG' }));
  await waitFor(() => expect(downloads).toHaveLength(1));
  expect(await (downloads[0].source as Blob).text()).toContain('"calculation_version":1');
  return rasterizedChart();
}

it('exports the spread band, individual runs and quality markers a treatment panel shows', async () => {
  const { grouped, search } = serveTreatments(api, [3]);
  const [line] = grouped.treatment_series!;
  line.min[0] = 3.5;
  grouped.series = grouped.runs.map(({ id }, index) =>
    series(id, {
      descriptor: { ...series(id).descriptor, metric_id: RUN_A, unit_id: null },
      qualities: ['good', index === 0 ? 'suspect' : 'good'],
    })
  );
  await openView(search);

  const sd = await exportPng();
  expect(sd.getOption().graphic).toContainEqual(
    expect.objectContaining({ style: expect.objectContaining({ text: 'Run mean ± 1 SD' }) })
  );
  expect(layers(sd)).toEqual(layers(liveChart()));
  expect(ofType(sd, 'line')).toHaveLength(1);
  expect(ofType(sd, 'scatter')).toHaveLength(0);
  expect(ofType(sd, 'custom')).toMatchObject([
    {
      data: [
        [0, expect.closeTo(3.7), expect.closeTo(4.5)],
        [12, 4.6, 5.4],
      ],
    },
  ]);

  await userEvent.click(screen.getByRole('checkbox', { name: 'Individual runs' }));
  await waitFor(() => expect(ofType(liveChart(), 'line')).toHaveLength(4));
  const withMembers = await exportPng();
  expect(layers(withMembers)).toEqual(layers(liveChart()));
  expect(ofType(withMembers, 'line')).toHaveLength(4);
  expect(ofType(withMembers, 'scatter')).toMatchObject([{ data: [[24, 4]] }]);

  await userEvent.click(screen.getByRole('checkbox', { name: 'Individual runs' }));
  await userEvent.click(screen.getByRole('radio', { name: 'Range' }));
  await screen.findByText('Run mean · Range of runs');
  const range = await exportPng();
  expect(range.getOption().graphic).toContainEqual(
    expect.objectContaining({
      style: expect.objectContaining({ text: 'Run mean · Range of runs' }),
    })
  );
  expect(layers(range)).toEqual(layers(liveChart()));
  expect(ofType(range, 'line')).toHaveLength(1);
  expect(ofType(range, 'custom')).toMatchObject([{ data: [[0, 3.5, 4.5], expect.anything()] }]);
});

it('exports the visible treatment window on its own axes', async () => {
  const { search } = serveTreatments(api, [3]);
  await openView(search);
  liveChart().dispatchAction({ type: 'dataZoom', start: 25, end: 75 });

  const exported = await exportPng();

  expect(liveChart().zoomWindow()).toMatchObject({ start: 25, end: 75 });
  expect(exported.zoomWindow()).toMatchObject({ start: 25, end: 75 });
  expect(exported.getOption()).toMatchObject({
    xAxis: [{ min: 0, max: 12, name: 'Elapsed hours' }],
    yAxis: [{ name: 'g/L' }],
  });
  expect(ofType(exported, 'custom')).toHaveLength(1);
});

it('exports individual runs without treatment layers', async () => {
  serveCompare(api, () =>
    comparison([series(RUN_A), series(RUN_B, { qualities: ['good', 'suspect'] })])
  );
  await openView();

  const exported = await exportPng();

  expect(layers(exported)).toEqual(layers(liveChart()));
  expect(ofType(exported, 'line')).toHaveLength(2);
  expect(ofType(exported, 'scatter')).toMatchObject([{ data: [[24, 4]] }]);
  expect(ofType(exported, 'custom')).toHaveLength(0);
});

/** Product counts from induction, when a feed also starts; glucose counts from its own file's start. */
function serveMixedOrigins() {
  const anchored = fixtureDescriptor(RUN_A, { unit_symbol: 'g/L' });
  const runIds = [RUN_A, RUN_B];
  const response = comparison(
    runIds.flatMap((runId) => {
      const acquisition = { ...anchored.acquisition, run_id: runId };
      return [
        series(runId, {
          times: [-6, 18],
          frame: 'anchor_relative',
          anchor_event_type: 'induction',
          descriptor: {
            ...anchored,
            acquisition,
            view: {
              ...anchored.view,
              frame: 'anchor_relative',
              anchor_event_id: `${runId}-induction`,
              anchor_event_type: 'induction',
              anchor_ts_utc: '2026-08-18T06:00:00Z',
            },
          },
        }),
        series(runId, {
          series_id: 'glucose',
          variable_name: 'glucose',
          variable_display_name: 'Glucose (g/L)',
          times: [0, 72],
          descriptor: {
            ...anchored,
            acquisition: {
              ...acquisition,
              native_origin: {
                schema_version: 1,
                kind: 'source_relative',
                data_source_id: '123e4567-e89b-42d3-a456-426614174002',
              },
            },
            view: { ...anchored.view, run_origin_ts_utc: null, run_origin_kind: null },
          },
        }),
      ];
    })
  );
  const [product] = response.metrics;
  serveCompare(api, () => ({
    ...response,
    metrics: [
      product,
      { ...product, variable_name: 'glucose', variable_display_name: 'Glucose (g/L)' },
    ],
    events: Object.fromEntries(
      runIds.map((runId) => [
        runId,
        ['induction', 'feed_start'].map((event_type) => ({
          id: `${runId}-${event_type}`,
          event_type,
          event_kind: event_type === 'induction' ? 'induction' : 'feed',
          event_ts_utc: '2026-08-18T06:00:00Z',
          time_source: 'manual',
          created_at: '2026-08-18T00:00:00Z',
          created_by: null,
          description: null,
        })),
      ])
    ),
  }));
}

it.each([
  {
    metric: 'Product Concentration',
    order: 'glucose,product_concentration',
    x: { name: 'Hours from induction', min: -6, max: 18 },
    rules: [0],
  },
  {
    metric: 'Glucose',
    order: 'product_concentration,glucose',
    x: { name: 'Elapsed hours', min: 0, max: 72 },
    rules: [],
  },
])('exports $metric on the time axis its panel shows when origins differ', async (shown) => {
  serveMixedOrigins();
  await openView(`runs=${RUN_A},${RUN_B}&align=induction&metrics=${shown.order}`);

  const linear = await exportPng(shown.metric);
  expect(placement(linear)).toMatchObject({ x: shown.x, y: { type: 'value' }, rules: shown.rules });
  expect(placement(linear)).toEqual(placement(liveChart()));
  expect(layers(linear)).toEqual(layers(liveChart()));

  await userEvent.click(screen.getByRole('button', { name: `${shown.metric} panel menu` }));
  await userEvent.click(await screen.findByRole('menuitemradio', { name: 'Log₁₀' }));
  const log = await exportPng(shown.metric);
  expect(placement(log)).toMatchObject({ x: shown.x, y: { type: 'log' }, rules: shown.rules });
  expect(placement(log)).toEqual(placement(liveChart()));
  expect(layers(log)).toEqual(layers(liveChart()));
});

it('exports every run at full strength while one is highlighted', async () => {
  serveCompare(api, () => comparison([series(RUN_A), series(RUN_B)]));
  await openView();
  const strokes = (chart: ChartDouble) =>
    (chart.getOption().series as Record<string, unknown>[]).map(({ lineStyle }) => lineStyle);
  const plain = strokes(await exportPng());

  await userEvent.click(screen.getByRole('button', { name: 'Highlight run_a in every chart' }));
  await waitFor(() => expect(strokes(liveChart())).not.toEqual(plain));

  expect(strokes(await exportPng())).toEqual(plain);
});

it('uses light colors for the figure, including flagged markers, when the screen is dark', async () => {
  const style = document.createElement('style');
  style.textContent =
    ':root { --chart-1: #eeffee; --chart-axis: #ffffff; } .chart-light { --chart-1: #001122; --chart-axis: #112233; }';
  document.head.appendChild(style);
  try {
    serveCompare(api, () =>
      comparison([series(RUN_A, { qualities: ['good', 'suspect'] }), series(RUN_B)])
    );
    await openView();
    const exported = await exportPng();
    expect(liveChart().getOption()).toMatchObject({ yAxis: [{ axisLabel: { color: '#ffffff' } }] });
    expect(exported.getOption()).toMatchObject({ yAxis: [{ axisLabel: { color: '#112233' } }] });
    expect(
      (exported.getOption().series as { type: string }[]).find((s) => s.type === 'scatter')
    ).toMatchObject({ itemStyle: { color: 'transparent', borderColor: '#001122' } });
  } finally {
    style.remove();
  }
});

it('copies a PNG with the same displayed data without a download', async () => {
  serveCompare(api, () => comparison([series(RUN_A), series(RUN_B)]));
  await openView();
  const downloads = captureDownloads();
  const write = vi.spyOn(navigator.clipboard, 'write').mockResolvedValue(undefined);
  vi.stubGlobal(
    'ClipboardItem',
    class {
      constructor(readonly items: Record<string, Promise<Blob>>) {}
      getType(type: string) {
        return this.items[type];
      }
    }
  );
  try {
    await userEvent.click(screen.getByRole('button', { name: 'Product Concentration panel menu' }));
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Copy image' }));
    await waitFor(() => expect(write).toHaveBeenCalled());
    const image = await write.mock.calls[0][0][0].getType('image/png');
    expect(image.type).toBe('image/png');
    expect(await image.text()).toContain('Elapsed hours,g/L');
    expect(downloads).toHaveLength(0);
  } finally {
    vi.unstubAllGlobals();
    write.mockRestore();
  }
});

it('prints partial run coverage, reduction and exclusions alongside the plotted numbers', async () => {
  const selected = series(RUN_A, { downsampled: true, original_point_count: 240 });
  serveCompare(api, () => ({
    ...comparison([selected]),
    quality_exclusions: [
      {
        descriptor: selected.descriptor,
        run_id: RUN_A,
        variable_name: 'product_concentration',
        unit: 'g/L',
        quality: 'bad',
        count: 3,
      },
    ],
  }));
  await openView();
  const chart = await exportPng();
  const notes = (chart.getOption().graphic as { style?: { text?: string } }[])
    .map((item) => item.style?.text)
    .join(' ');
  expect(notes).toContain('1 of 2 runs');
  expect(notes).toContain('2 of 240 points');
  expect(notes).toContain('3 excluded');
});

it('distinguishes duplicate run names and attributes only matching exclusions', async () => {
  const a = series(RUN_A);
  const other = {
    ...a.descriptor,
    acquisition: { ...a.descriptor.acquisition, id: RUN_B, source_kind: 'assay' as const },
  };
  const response = comparison([a, series(RUN_B)]);
  serveCompare(api, () => ({
    ...response,
    runs: response.runs.map((run) => ({ ...run, name: 'Vessel' })),
    quality_exclusions: [a.descriptor, other, { ...a.descriptor, unit_id: RUN_B }].map(
      (descriptor, i) => ({
        descriptor,
        run_id: RUN_A,
        variable_name: 'product_concentration',
        unit: 'g/L',
        quality: 'bad' as const,
        count: i + 1,
      })
    ),
  }));
  await openView();
  const chart = await exportPng();
  const labels = (chart.getOption().graphic as { style?: { text?: string } }[]).map(
    (g) => g.style?.text
  );
  expect(labels).toContain('[1] Vessel (1)');
  expect(labels).toContain('[2] Vessel (2)');
  expect(labels.filter((t) => t?.includes('excluded'))).toEqual([
    expect.stringMatching(/^Vessel \(1\) · Online .*1 excluded/),
  ]);
});
