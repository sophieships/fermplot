// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  MAX_METRIC_COLUMN_WIDTH,
  MIN_METRIC_COLUMN_WIDTH,
  metricColumnWidth,
} from '../lib/metric-column-width';

// The test DOM has no canvas, so these exercise the character-advance fallback rather
// than the measured path the browser takes. That is the point: the fallback is what the
// server and this suite size a column with, and it has to land in the same band.

describe('metricColumnWidth', () => {
  // The spec's own short example. Its header needs less than the band's floor, so the
  // floor is what it gets -- a column narrower than 96 would be a different table.
  it('gives the spec’s short example the minimum', () => {
    expect(metricColumnWidth({ name: 'Titer', unit: 'g/L', aggregation: 'last' })).toBe(
      MIN_METRIC_COLUMN_WIDTH
    );
  });

  // The spec's long example. A fixed 120 is where the three-line header came from: the
  // unit alone is 86px.
  it('gives a long unit more room than the short one', () => {
    const long = metricColumnWidth({
      name: 'VCD',
      unit: '10⁶ cells/mL',
      aggregation: 'max',
    });
    expect(long).toBeGreaterThan(MIN_METRIC_COLUMN_WIDTH);
    expect(long).toBeLessThanOrEqual(MAX_METRIC_COLUMN_WIDTH);
  });

  // A reference display name can run to anything; the column stops at the spec's widest
  // and the header truncates with its full label in `title` from there.
  it('never exceeds the band, whatever the name', () => {
    expect(
      metricColumnWidth({
        name: 'Product Concentration by immunoassay',
        unit: 'mg/mL',
        aggregation: 'mean',
      })
    ).toBe(MAX_METRIC_COLUMN_WIDTH);
  });

  it('sizes a unitless metric from its name alone', () => {
    const unitless = metricColumnWidth({ name: 'pH', aggregation: 'last' });
    expect(unitless).toBe(MIN_METRIC_COLUMN_WIDTH);
  });

  // Every column width in the spec's table is a multiple of the 4px base grid.
  it('lands on the 4px grid', () => {
    for (const unit of ['g/L', '10⁶ cells/mL', '%', 'mmol/L kg⁻¹']) {
      expect(metricColumnWidth({ name: 'Metric', unit, aggregation: 'mean' }) % 4).toBe(0);
    }
  });
});

// The canvas is opt-in. Until the page's fonts are loaded a measurement would read the
// fallback face and be cached for the session, so a column is sized by character advance
// until the caller says the faces are in.
describe('metricColumnWidth measuring', () => {
  const parts = { name: 'Titer', unit: 'g/L', aggregation: 'last' };
  let measured = 0;
  const getContext = vi.fn(() => ({
    set font(_font: string) {},
    measureText: () => ({ width: measured }),
  }));

  beforeEach(() => {
    vi.resetModules();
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

  it('leaves the canvas alone unless asked to measure', async () => {
    const { metricColumnWidth, MIN_METRIC_COLUMN_WIDTH } = await import(
      '../lib/metric-column-width'
    );
    measured = 1000;

    expect(metricColumnWidth(parts)).toBe(MIN_METRIC_COLUMN_WIDTH);
    expect(getContext).not.toHaveBeenCalled();
  });

  it('measures when asked, and remembers until the cache is cleared', async () => {
    const { metricColumnWidth, clearMetricColumnWidthCache, MAX_METRIC_COLUMN_WIDTH } =
      await import('../lib/metric-column-width');

    measured = 20;
    const narrow = metricColumnWidth(parts, { measure: true });
    expect(narrow).toBeLessThan(MAX_METRIC_COLUMN_WIDTH);

    // A wider face now — say the web font just arrived — but the cache still answers.
    measured = 1000;
    expect(metricColumnWidth(parts, { measure: true })).toBe(narrow);

    clearMetricColumnWidthCache();
    expect(metricColumnWidth(parts, { measure: true })).toBe(MAX_METRIC_COLUMN_WIDTH);
  });
});
