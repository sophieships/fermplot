// @vitest-environment happy-dom
import type { EChartsType } from 'echarts/core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { captureDownloads } from '@/__tests__/downloads';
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

import { pngWithProvenance } from '../chart-export-provenance';
import { type ExportMetricPanelInput, exportMetricPanelChart } from '../export-run-chart';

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

let downloads: ReturnType<typeof captureDownloads>;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-08-16T09:30:00Z'));
  downloads = captureDownloads();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  mocks.initCalls.length = 0;
  mocks.setOptions.length = 0;
  mocks.dataURLCalls.length = 0;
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

  it('names the file after the run, the metric and the day', () => {
    exportPanel();

    expect(downloads).toEqual([
      { source: mocks.pngDataURL, filename: 'fed-batch-run-42-acidity-ph-2026-08-16.png' },
    ]);
  });

  it('disposes the offscreen instance when the download fails', () => {
    vi.mocked(HTMLAnchorElement.prototype.click).mockImplementationOnce(() => {
      throw new Error('download blocked');
    });

    expect(() => exportPanel()).toThrow('download blocked');

    expect(mocks.initCalls.at(-1)?.chart.isDisposed()).toBe(true);
  });
});

it('embeds displayed revision provenance without changing PNG image chunks', () => {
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
