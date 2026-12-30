// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  MAX_METRIC_COLUMN_WIDTH,
  MIN_METRIC_COLUMN_WIDTH,
  metricColumnWidth,
} from '../lib/metric-column-width';

// The test DOM has no canvas, so these exercise the character-advance fallback.

describe('metricColumnWidth', () => {
  it('gives a long unit more room than the short one', () => {
    const long = metricColumnWidth({
      name: 'VCD',
      unit: '10⁶ cells/mL',
      aggregation: 'max',
    });
    expect(long).toBeGreaterThan(MIN_METRIC_COLUMN_WIDTH);
    expect(long).toBeLessThanOrEqual(MAX_METRIC_COLUMN_WIDTH);
  });
});

describe('metricColumnWidth measuring', () => {
  const parts = { name: 'Titer', unit: 'g/L', aggregation: 'last' };
  let measured = 0;
  const getContext = vi.fn(() => ({
    set font(_font: string) {},
    measureText: () => ({ width: measured }),
  }));

  beforeEach(() => {
    vi.resetModules();
    getContext.mockClear();
    vi.stubGlobal('HTMLCanvasElement', class {});
    Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', {
      value: getContext,
      configurable: true,
    });
    vi.spyOn(document, 'createElement').mockImplementation(
      () => Object.create(HTMLCanvasElement.prototype) as HTMLCanvasElement
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('measures when asked, and remembers until the cache is cleared', async () => {
    const { metricColumnWidth, clearMetricColumnWidthCache, MAX_METRIC_COLUMN_WIDTH } =
      await import('../lib/metric-column-width');

    measured = 20;
    const narrow = metricColumnWidth(parts, { measure: true });
    expect(narrow).toBeLessThan(MAX_METRIC_COLUMN_WIDTH);

    measured = 1000;
    expect(metricColumnWidth(parts, { measure: true })).toBe(narrow);

    clearMetricColumnWidthCache();
    expect(metricColumnWidth(parts, { measure: true })).toBe(MAX_METRIC_COLUMN_WIDTH);
  });
});
