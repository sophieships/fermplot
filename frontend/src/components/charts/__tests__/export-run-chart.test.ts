import type { EChartsType } from 'echarts/core';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defaultAxisAssignment } from '../run-time-series-layout';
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
}));

/**
 * happy-dom cannot paint a 2d context, so the PNG path is rendered with the SVG
 * painter and only the `getDataURL` call it makes is observed. What the module
 * asked for is still asserted -- the recorded init options carry the renderer it
 * requested, not the one it got.
 */
vi.mock('echarts/core', async (importOriginal) => {
  const actual = await importOriginal<typeof import('echarts/core')>();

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

const layout = defaultAxisAssignment(fourUnitRun.variables);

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

  it('backs the figure in white however the UI is themed', async () => {
    const svg = await exportedSVG();

    expect(svg).toMatch(/<rect[^>]*fill="#ffffff"/);
  });

  // Interaction chrome would otherwise be baked into the published figure, and an
  // animating chart would be captured part-way through its first transition.
  it('strips the toolbox and zoom slider and does not animate', async () => {
    await exportedSVG();

    expect(mocks.setOptions.at(-1)).toMatchObject({
      animation: false,
      backgroundColor: '#ffffff',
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

  it('disposes the offscreen instance', async () => {
    await exportedSVG();

    expect(mocks.initCalls.at(-1)?.chart.isDisposed()).toBe(true);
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
      { type: 'png', pixelRatio: EXPORT_PIXEL_RATIO, backgroundColor: '#ffffff' },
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
});
