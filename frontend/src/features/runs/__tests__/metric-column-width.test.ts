import { describe, expect, it } from 'vitest';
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
