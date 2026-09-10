import { assaySeriesForSnapshot } from '@/features/runs/lib/run-panel-data';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
  fixtureDescriptor,
} from '@/lib/validation/__tests__/series-fixtures';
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
  actualInit: null as typeof import('echarts/core').init | null,
}));

// happy-dom cannot paint a 2d context: the PNG path renders with the SVG painter, and
// the recorded init options carry the renderer requested, not the one used.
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
  exportMetricPanelChart,
  exportRunChart,
} from '../export-run-chart';

const X_AXIS_NAME_HALF_HEIGHT_PX = 6;

const layout = defaultAxisAssignment(fourUnitRun.variables);

const runEvents: RunEventSummary[] = ['inoculation', 'feed_start', 'induction', 'harvest'].map(
  (event_type, index) => ({
    id: `ev-${index}`,
    event_type,
    event_ts_utc: `2026-01-01T0${index}:00:00Z`,
    time_source: 'synthetic',
    created_at: '2026-01-01T00:00:00Z',
  })
);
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

const assayResult: AssayResultRead = {
  acquisition_id: FIXTURE_ACQUISITION_ID,
  acquisition_source_segment_id: null,
  observation_origin: fixtureOrigin(),
  descriptor: fixtureDescriptor(fourUnitRun.run_id, { unit_symbol: 'AU' }),
  id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
  sample_id: assaySample.id,
  run_id: fourUnitRun.run_id,
  measurement_type_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
  metric_code: 'OD600',
  metric_display_name: 'OD600',
  canonical_status: 'no_canonical_unit',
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

  it('draws and names every axis the layout assigns', async () => {
    const svg = await exportedSVG();

    for (const name of ['Dissolved Oxygen (%)', 'pH (pH)', 'OD600 (AU)', 'Temperature (°C)']) {
      expect(svg).toContain(`>${name} · Acquisition · 123e4567</text>`);
    }
  });

  it('backs the figure in white', async () => {
    const svg = await exportedSVG();

    expect(svg).toMatch(new RegExp(`<rect[^>]*fill="${UNSTYLED_CHART_THEME.card}"`));
  });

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

  it('budgets the grid for the width it renders at', async () => {
    await exportedSVG();
    const expected = axisLayout(EXPORT_WIDTH_PX, [1, 2, 3, 4]);

    expect(mocks.setOptions.at(-1)?.grid).toMatchObject({
      left: expected.gridLeft,
      right: expected.gridRight,
    });
  });

  it('reserves no room for the zoom slider it does not draw', async () => {
    const svg = await exportedSVG();

    expect(mocks.setOptions.at(-1)?.grid).toMatchObject({ bottom: X_AXIS_BAND_PX });
    const nameCenter = Number(
      /<text[^>]*transform="translate\([-\d.]+ ([-\d.]+)\)"[^>]*>Time \(h\)/.exec(svg)?.[1]
    );
    expect(nameCenter).toBeGreaterThan(0);
    expect(nameCenter + X_AXIS_NAME_HALF_HEIGHT_PX).toBeLessThan(EXPORT_HEIGHT_PX);
    expect(nameCenter).toBeGreaterThan(EXPORT_HEIGHT_PX - BOTTOM_BAND_PX);
  });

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

  it('releases the blob URL only after the download has had its turn', async () => {
    await exportedSVG();

    expect(revoked).toEqual([]);
    vi.runAllTimers();
    expect(revoked).toEqual(['blob:stub-1']);
  });

  it('draws the assay overlay it is given', async () => {
    const group = assaySeriesForSnapshot([assayResult], [assaySample]).series[0];
    const assayLayout = {
      ...layout,
      axes: layout.axes.map((axis, index) =>
        index === 2 ? { ...axis, variables: [...axis.variables, group.key] } : axis
      ),
    };
    exportRunChart({
      data: fourUnitRun,
      layout: assayLayout,
      format: 'svg',
      runName: 'Fed-batch Run 42',
      overlay: { results: [assayResult], samples: [assaySample] },
    });
    const blob = blobs.at(-1);
    if (!blob) throw new Error('the SVG export never handed a blob to createObjectURL');

    expect(await blob.text()).toContain('>OD600 · Acquisition · 123e4567</text>');
  });

  // An option built without `flaggedPoints` exports an image that draws suspect and
  // invalidated points as ordinary ones.
  it('draws the flag markers the panel was given', () => {
    exportMetricPanelChart({
      runName: 'Fed-batch Run 42',
      chart: {
        metricName: 'Acidity (pH)',
        unit: null,
        points: [
          [0, 7.05],
          [12, 6.98],
          [24, 6.9],
        ],
        gapSpans: [],
        assayPoints: [],
        flaggedPoints: [
          { hours: 12, value: 6.98, quality: 'suspect' },
          { hours: 24, value: 6.9, quality: 'bad' },
        ],
        events: [],
        productionBand: null,
        xDomain: [0, 24],
        xMode: 'relative',
        clockOriginMs: null,
        slot: 0,
      },
    });

    const series = (mocks.setOptions.at(-1)?.series as Array<Record<string, unknown>>) ?? [];
    const scatters = series.filter((entry) => entry.type === 'scatter');
    expect(scatters).toHaveLength(2);
    expect(scatters.map((entry) => entry.data)).toEqual([[[12, 6.98]], [[24, 6.9]]]);
    expect(scatters[0].symbol).not.toBe(scatters[1].symbol);
  });

  it('draws the run events it is given on their own annotation series', async () => {
    exportRunChart({
      data: fourUnitRun,
      layout,
      format: 'svg',
      runName: 'Fed-batch Run 42',
      events: runEvents,
    });
    const blob = blobs.at(-1);
    if (!blob) throw new Error('the SVG export never handed a blob to createObjectURL');
    const svg = await blob.text();

    const series = (mocks.setOptions.at(-1)?.series as Array<Record<string, unknown>>) ?? [];
    expect(series.filter((entry) => entry.id === RUN_EVENT_SERIES_ID)).toHaveLength(1);
    expect((mocks.setOptions.at(-1)?.legend as { data: string[] }).data).not.toContain(
      RUN_EVENT_SERIES_ID
    );
    for (const label of runEventLabels) expect(svg).toContain(`>${label}</text>`);
  });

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

  // A run with no variables yields no y axes, which ECharts throws on.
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
    expect(revoked).toEqual([]);
  });

  it('disposes the offscreen instance', () => {
    exportPNG();

    expect(mocks.initCalls.at(-1)?.chart.isDisposed()).toBe(true);
  });

  // The mock paints with SVG, so nothing above notices a dropped CanvasRenderer.
  it('registers the canvas renderer the raster needs', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const chart = mocks.actualInit?.(container, undefined, { width: 100, height: 100 });

    expect(chart?.getZr().painter.type).toBe('canvas');

    chart?.dispose();
    container.remove();
  });
});

it('embeds displayed revision provenance without changing PNG image chunks', async () => {
  const { pngWithProvenance } = await import('../chart-export-provenance');
  const png =
    'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLbtAAAAABJRU5ErkJggg==';
  const provenance = {
    input_revisions: [{ run_id: fourUnitRun.run_id, data_revision: '9007199254740993' }],
    catalog_fingerprint: 'a'.repeat(64),
  };
  const encoded = pngWithProvenance(png, provenance);
  const original = atob(png.split(',')[1]);
  const output = atob(encoded.split(',')[1]);
  expect(output.slice(0, original.length - 12)).toBe(original.slice(0, -12));
  expect(output.slice(-12)).toBe(original.slice(-12));
  expect(output).toContain('iTXt');
  expect(output).toContain(JSON.stringify(provenance));
});
