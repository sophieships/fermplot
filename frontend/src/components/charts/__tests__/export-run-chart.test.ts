// @vitest-environment happy-dom
import type { EChartsType } from 'echarts/core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LIGHT_CHART_CLASS, UNSTYLED_CHART_THEME } from '@/lib/chart-theme';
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

// happy-dom cannot paint a 2d context: the export renders with the SVG painter, and
// the recorded init options carry the renderer requested, not the one used.
vi.mock('echarts/core', async (importOriginal) => {
  const actual = await importOriginal<typeof import('echarts/core')>();
  const { SVGRenderer } = await import('echarts/renderers');
  actual.use([SVGRenderer]);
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

import { exportMetricPanelChart, type ExportMetricPanelInput } from '../export-run-chart';

const panel: ExportMetricPanelInput['chart'] = {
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
};

const clicks: Array<{ href: string | null; download: string; connected: boolean }> = [];

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-08-16T09:30:00Z'));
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
  vi.restoreAllMocks();
  mocks.initCalls.length = 0;
  mocks.setOptions.length = 0;
  mocks.dataURLCalls.length = 0;
  clicks.length = 0;
});

function exportPanel(runName = 'Fed-batch Run 42'): void {
  exportMetricPanelChart({ runName, chart: panel });
}

describe('exportMetricPanelChart', () => {
  it('asks the canvas renderer for a 2x white-backed raster', () => {
    exportPanel();

    expect(mocks.initCalls.at(-1)?.opts).toMatchObject({ renderer: 'canvas' });
    expect(mocks.dataURLCalls).toEqual([
      { type: 'png', pixelRatio: 2, backgroundColor: UNSTYLED_CHART_THEME.card },
    ]);
    expect(mocks.setOptions.at(-1)).toMatchObject({ animation: false, dataZoom: [] });
  });

  it('draws in the light theme whatever the UI is set to', () => {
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
      exportPanel();

      expect(readClasses).toContain(LIGHT_CHART_CLASS);
      expect(JSON.stringify(mocks.setOptions.at(-1))).not.toContain('rebeccapurple');
    } finally {
      spy.mockRestore();
      document.documentElement.style.removeProperty('--chart-axis');
    }
  });

  // An option built without `flaggedPoints` exports an image that draws suspect and
  // invalidated points as ordinary ones.
  it('draws the flag markers the panel was given', () => {
    exportPanel();

    const series = (mocks.setOptions.at(-1)?.series as Array<Record<string, unknown>>) ?? [];
    const scatters = series.filter((entry) => entry.type === 'scatter');
    expect(scatters).toHaveLength(2);
    expect(scatters.map((entry) => entry.data)).toEqual([[[12, 6.98]], [[24, 6.9]]]);
    expect(scatters[0].symbol).not.toBe(scatters[1].symbol);
  });

  it('names the file after the run, the metric and the day, and leaves no anchor behind', () => {
    exportPanel();

    expect(clicks).toEqual([
      {
        href: mocks.pngDataURL,
        download: 'fed-batch-run-42-acidity-ph-2026-08-16.png',
        connected: true,
      },
    ]);
    expect(document.querySelectorAll('a[download]')).toHaveLength(0);
  });

  it('names the file after nothing sluggable with a generic stand-in', () => {
    exportPanel('—');

    expect(clicks.at(-1)?.download).toBe('run-acidity-ph-2026-08-16.png');
  });

  it('cleans up after a click the browser refuses', () => {
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {
      throw new Error('download blocked');
    });

    expect(() => exportPanel()).toThrow('download blocked');

    expect(document.querySelectorAll('a[download]')).toHaveLength(0);
    expect(mocks.initCalls.at(-1)?.chart.isDisposed()).toBe(true);
  });

  it('disposes the offscreen instance', () => {
    exportPanel();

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
