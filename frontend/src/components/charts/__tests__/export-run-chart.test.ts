// @vitest-environment happy-dom
import type { EChartsType } from 'echarts/core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LIGHT_CHART_CLASS, UNSTYLED_CHART_THEME } from '@/lib/chart-theme';
import type { RunDataResponse, RunEventSummary } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import { RUN_EVENT_SERIES_ID } from '../run-event-markers';
import { axisLayout } from '../run-time-series-layout';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { BOTTOM_BAND_PX, X_AXIS_BAND_PX } from '../run-time-series-option';
import { fourUnitRun } from './fixtures/synthetic-runs';

interface InitCall {
  opts: { renderer?: string; width?: number; height?: number };
  chart: EChartsType;
}

const mocks = vi.hoisted(() => ({
  initCalls: [] as InitCall[],
  setOptions: [] as Array<Record<string, unknown>>,
  dataURLCalls: [] as Array<Record<string, unknown> | undefined>,
  pngDataURL: 'data:image/png;base64,STUB',
  /** The unmocked `init`, so one test can observe the renderers this module registered. */
  actualInit: null as typeof import('echarts/core').init | null,
}));

/**
 * happy-dom cannot paint a 2d context, so the PNG path is rendered with the SVG
 * painter and only the `getDataURL` call it makes is observed. What the module
 * asked for is still asserted -- the recorded init options carry the renderer it
 * requested, not the one it got.
 */
vi.mock('echarts/core', async (importOriginal) => {
  const actual = await importOriginal<typeof import('echarts/core')>();
  mocks.actualInit = actual.init;

  return {
    ...actual,
    init: (dom: HTMLElement, theme: unknown, opts: InitCall['opts']) => {
      const chart = actual.init(dom, theme as undefined, { ...opts, renderer: 'svg' });
      mocks.initCalls.push({ opts, chart });

      const setOption = chart.setOption.bind(chart);
      chart.setOption = (option: Record<string, unknown>) => {
        mocks.setOptions.push(option);
        setOption(option);
      };
      chart.getDataURL = (dataURLOpts?: Record<string, unknown>) => {
        mocks.dataURLCalls.push(dataURLOpts);
        return mocks.pngDataURL;
      };
      return chart;
    },
  };
});

import {
  EXPORT_HEIGHT_PX,
  EXPORT_PIXEL_RATIO,
  EXPORT_WIDTH_PX,
  exportRunChart,
} from '../export-run-chart';

/** Half the axis name's glyph box, so the assertion is about its lowest pixel. */
const X_AXIS_NAME_HALF_HEIGHT_PX = 6;

const layout = defaultAxisAssignment(fourUnitRun.variables);

/** `fourUnitRun` spans t = 0..3 h, so one event lands on each plotted hour. */
const RUN_START = '2026-01-01T00:00:00Z';
const runEvents: RunEventSummary[] = ['inoculation', 'feed_start', 'induction', 'harvest'].map(
  (event_type, index) => ({
    id: `ev-${index}`,
    event_type,
    event_ts_utc: `2026-01-01T0${index}:00:00Z`,
    time_source: 'synthetic',
    created_at: '2026-01-01T00:00:00Z',
  })
);
/** What those types read as on the chart: the marker humanises the wire code. */
const runEventLabels = ['Inoculation', 'Feed start', 'Induction', 'Harvest'];
const emptyRun: RunDataResponse = { ...fourUnitRun, variables: [] };

const assaySample: SampleRead = {
  id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
  run_id: fourUnitRun.run_id,
  sample_code: 'S-001',
  sample_time_hours: 2,
  time_source: 'manual',
  created_at: '2026-06-01T00:00:00Z',
  updated_at: '2026-06-01T00:00:00Z',
};

/** Matches `fourUnitRun`'s OD600 variable, which is what puts it on the chart. */
const assayResult: AssayResultRead = {
  id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
  sample_id: assaySample.id,
  run_id: fourUnitRun.run_id,
  measurement_type_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
  metric_code: 'OD600',
  metric_display_name: 'OD600',
  value_numeric: 1.5,
  unit_symbol: 'AU',
  quality: 'good',
  created_at: '2026-06-01T00:00:00Z',
  updated_at: '2026-06-01T00:00:00Z',
};

const originalCreateObjectURL = URL.createObjectURL;
const originalRevokeObjectURL = URL.revokeObjectURL;
const blobs: Blob[] = [];
const revoked: string[] = [];
const clicks: Array<{ href: string | null; download: string; connected: boolean }> = [];

beforeEach(() => {
  // Date for the filename's day, the timers for the object URL's grace period.
  vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] });
  vi.setSystemTime(new Date('2026-08-16T09:30:00Z'));
  URL.createObjectURL = ((blob: Blob) => {
    blobs.push(blob);
    return `blob:stub-${blobs.length}`;
  }) as typeof URL.createObjectURL;
  URL.revokeObjectURL = ((url: string) => {
    revoked.push(url);
  }) as typeof URL.revokeObjectURL;
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
    this: HTMLAnchorElement
  ) {
    clicks.push({
      href: this.getAttribute('href'),
      download: this.download,
      connected: this.isConnected,
    });
  });
});

afterEach(() => {
  vi.useRealTimers();
  URL.createObjectURL = originalCreateObjectURL;
  URL.revokeObjectURL = originalRevokeObjectURL;
  vi.restoreAllMocks();
  mocks.initCalls.length = 0;
  mocks.setOptions.length = 0;
  mocks.dataURLCalls.length = 0;
  blobs.length = 0;
  revoked.length = 0;
  clicks.length = 0;
});

async function exportedSVG(): Promise<string> {
  exportRunChart({ data: fourUnitRun, layout, format: 'svg', runName: 'Fed-batch Run 42' });

  const blob = blobs.at(-1);
  if (!blob) throw new Error('the SVG export never handed a blob to createObjectURL');
  return blob.text();
}

describe('exportRunChart size', () => {
  // Pinned to the literals rather than the constants: every other assertion in
  // this file reads the constants, so shrinking them would move the lot together
  // and leave the menu labels in data-tab.tsx as the only thing telling the
  // truth. 1200x400 is the legacy export size the reports were laid out for.
  it('is the legacy 1200x400, rasterised at 2x', () => {
    expect([EXPORT_WIDTH_PX, EXPORT_HEIGHT_PX, EXPORT_PIXEL_RATIO]).toEqual([1200, 400, 2]);
  });
});

describe('exportRunChart SVG', () => {
  it('renders at the legacy publication size', async () => {
    const svg = await exportedSVG();

    expect(mocks.initCalls.at(-1)?.opts).toMatchObject({
      renderer: 'svg',
      width: EXPORT_WIDTH_PX,
      height: EXPORT_HEIGHT_PX,
    });
    expect(svg).toContain(`viewBox="0 0 ${EXPORT_WIDTH_PX} ${EXPORT_HEIGHT_PX}"`);
  });

  // The point of exporting rather than screenshotting: every axis the layout
  // assigns is drawn and named, at the width the option was budgeted for.
  it('draws and names every axis the layout assigns', async () => {
    const svg = await exportedSVG();

    for (const name of ['Dissolved Oxygen (%)', 'pH (pH)', 'OD600 (AU)', 'Temperature (°C)']) {
      expect(svg).toContain(`>${name}</text>`);
    }
  });

  // The light `--card` token, which is white. Read through `lightChartTheme`, so
  // in this DOM -- no stylesheet -- it is the fallback of the same colour.
  it('backs the figure in white', async () => {
    const svg = await exportedSVG();

    expect(svg).toMatch(new RegExp(`<rect[^>]*fill="${UNSTYLED_CHART_THEME.card}"`));
  });

  // The white background alone would not catch a dark-theme figure: it keeps
  // the background and draws near-invisible axes on top. The light values live
  // in the stylesheet, under the `.chart-light` block `lightChartTheme` reads
  // through, and happy-dom applies no stylesheet -- so what is asserted here is
  // that the export reads through that element and never off the document root,
  // which is what the UI's own theme is on. The colours themselves are a Chrome
  // check.
  it('draws in the light theme whatever the UI is set to', async () => {
    document.documentElement.style.setProperty('--chart-axis', 'rebeccapurple');
    const original = window.getComputedStyle.bind(window);
    const readClasses: string[] = [];
    const spy = vi
      .spyOn(window, 'getComputedStyle')
      .mockImplementation((element: Element, pseudo?: string | null) => {
        readClasses.push((element as HTMLElement).className);
        return original(element, pseudo);
      });

    try {
      const svg = await exportedSVG();

      expect(readClasses).toContain(LIGHT_CHART_CLASS);
      expect(svg).not.toContain('rebeccapurple');
    } finally {
      spy.mockRestore();
      document.documentElement.style.removeProperty('--chart-axis');
    }
  });

  // The instance is sized 1200px wide; an option budgeted for a different width
  // still renders, it just crowds its axes into the margin.
  it('budgets the grid for the width it renders at', async () => {
    await exportedSVG();
    const expected = axisLayout(EXPORT_WIDTH_PX, [1, 2, 3, 4]);

    expect(mocks.setOptions.at(-1)?.grid).toMatchObject({
      left: expected.gridLeft,
      right: expected.gridRight,
    });
  });

  // #478 made the on-screen bottom band absolute so a 300px canvas could clear the
  // zoom slider. This figure draws no slider, so reserving that 44px would cost the
  // published plot 44px of height for nothing -- and on a 400px canvas that is 11%
  // of it. The band asked for here is the labels-and-name one.
  it('reserves no room for the zoom slider it does not draw', async () => {
    const svg = await exportedSVG();

    expect(mocks.setOptions.at(-1)?.grid).toMatchObject({ bottom: X_AXIS_BAND_PX });
    // Rendered, not just asked for: the axis name still has to land on the canvas
    // once `containLabel` has had its say.
    const nameCenter = Number(
      /<text[^>]*transform="translate\([-\d.]+ ([-\d.]+)\)"[^>]*>Time \(h\)/.exec(svg)?.[1]
    );
    expect(nameCenter).toBeGreaterThan(0);
    expect(nameCenter + X_AXIS_NAME_HALF_HEIGHT_PX).toBeLessThan(EXPORT_HEIGHT_PX);
    // And the plot is taller than it would have been carrying the slider's band.
    expect(nameCenter).toBeGreaterThan(EXPORT_HEIGHT_PX - BOTTOM_BAND_PX);
  });

  // Interaction chrome would otherwise be baked into the published figure, and an
  // animating chart would be captured part-way through its first transition.
  it('strips the toolbox and zoom slider and does not animate', async () => {
    await exportedSVG();

    expect(mocks.setOptions.at(-1)).toMatchObject({
      animation: false,
      backgroundColor: UNSTYLED_CHART_THEME.card,
      toolbox: { show: false },
      dataZoom: [],
    });
  });

  it('names the file after the run and the day, and leaves no anchor behind', async () => {
    await exportedSVG();

    expect(clicks).toEqual([
      { href: 'blob:stub-1', download: 'fed-batch-run-42-2026-08-16.svg', connected: true },
    ]);
    expect(document.querySelectorAll('a[download]')).toHaveLength(0);
  });

  // Revoking in the click's own task aborts the download on some browsers, so
  // the URL has to outlive the call that started it.
  it('releases the blob URL only after the download has had its turn', async () => {
    await exportedSVG();

    expect(revoked).toEqual([]);
    vi.runAllTimers();
    expect(revoked).toEqual(['blob:stub-1']);
  });

  // The mounted chart draws assay results over the run series. The export takes
  // the overlay as an argument, so nothing but a render proves it is spent.
  it('draws the assay overlay it is given', async () => {
    exportRunChart({
      data: fourUnitRun,
      layout,
      format: 'svg',
      runName: 'Fed-batch Run 42',
      overlay: { results: [assayResult], samples: [assaySample] },
    });
    const blob = blobs.at(-1);
    if (!blob) throw new Error('the SVG export never handed a blob to createObjectURL');

    expect(await blob.text()).toContain('>OD600 (assay)</text>');
  });

  // The published figure has to match the screen, events included -- and they now
  // ride a dedicated annotation series, which the export gets only because it
  // shares the option builder. Rendered, not asserted off the option: the
  // markLine component has to be registered here too or ECharts drops it.
  it('draws the run events it is given on their own annotation series', async () => {
    exportRunChart({
      data: fourUnitRun,
      layout,
      format: 'svg',
      runName: 'Fed-batch Run 42',
      events: runEvents,
      runStartTsUtc: RUN_START,
    });
    const blob = blobs.at(-1);
    if (!blob) throw new Error('the SVG export never handed a blob to createObjectURL');
    const svg = await blob.text();

    const series = (mocks.setOptions.at(-1)?.series as Array<Record<string, unknown>>) ?? [];
    expect(series.filter((entry) => entry.id === RUN_EVENT_SERIES_ID)).toHaveLength(1);
    // Nothing in the legend gained an entry for it.
    expect((mocks.setOptions.at(-1)?.legend as { data: string[] }).data).not.toContain(
      RUN_EVENT_SERIES_ID
    );
    for (const label of runEventLabels) expect(svg).toContain(`>${label}</text>`);
  });

  // A click that throws must not strand the anchor in the body or the object URL
  // in the browser's table -- the cleanup order is what makes both true.
  it('cleans up after a click the browser refuses', async () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('download blocked');
    });

    expect(() =>
      exportRunChart({ data: fourUnitRun, layout, format: 'svg', runName: 'Fed-batch Run 42' })
    ).toThrow('download blocked');

    expect(document.querySelectorAll('a[download]')).toHaveLength(0);
    vi.runAllTimers();
    expect(revoked).toEqual(['blob:stub-1']);
  });

  it('names the file after nothing sluggable with a generic stand-in', async () => {
    exportRunChart({ data: fourUnitRun, layout, format: 'svg', runName: '—' });

    expect(clicks.at(-1)?.download).toBe('run-2026-08-16.svg');
  });

  it('disposes the offscreen instance', async () => {
    await exportedSVG();

    expect(mocks.initCalls.at(-1)?.chart.isDisposed()).toBe(true);
  });

  // A run with no variables yields no y axes, which ECharts throws on. The
  // instance still has to go, or every click leaks one.
  it('disposes the offscreen instance when the render throws', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);

    expect(() =>
      exportRunChart({
        data: emptyRun,
        layout: defaultAxisAssignment(emptyRun.variables),
        format: 'svg',
        runName: 'Empty run',
      })
    ).toThrow();

    expect(mocks.initCalls.at(-1)?.chart.isDisposed()).toBe(true);
    consoleError.mockRestore();
  });
});

describe('exportRunChart PNG', () => {
  function exportPNG(): void {
    exportRunChart({ data: fourUnitRun, layout, format: 'png', runName: 'Fed-batch Run 42' });
  }

  it('asks the canvas renderer for a 2x white-backed raster', () => {
    exportPNG();

    expect(mocks.initCalls.at(-1)?.opts).toMatchObject({
      renderer: 'canvas',
      width: EXPORT_WIDTH_PX,
      height: EXPORT_HEIGHT_PX,
    });
    expect(mocks.dataURLCalls).toEqual([
      { type: 'png', pixelRatio: EXPORT_PIXEL_RATIO, backgroundColor: UNSTYLED_CHART_THEME.card },
    ]);
  });

  it('downloads the data URL under the run filename', () => {
    exportPNG();

    expect(clicks).toEqual([
      { href: mocks.pngDataURL, download: 'fed-batch-run-42-2026-08-16.png', connected: true },
    ]);
    // Nothing to revoke: `getDataURL` returns a data: URL, not an object URL.
    expect(revoked).toEqual([]);
  });

  it('disposes the offscreen instance', () => {
    exportPNG();

    expect(mocks.initCalls.at(-1)?.chart.isDisposed()).toBe(true);
  });

  // The mock paints everything with the SVG painter, so nothing above would
  // notice this module dropping CanvasRenderer from its echarts.use() -- and at
  // runtime the mounted chart registers it too, which would hide the break until
  // someone exported a PNG from a page without a chart.
  it('registers the canvas renderer the raster needs', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const chart = mocks.actualInit?.(container, undefined, { width: 100, height: 100 });

    expect(chart?.getZr().painter.type).toBe('canvas');

    chart?.dispose();
    container.remove();
  });
});
