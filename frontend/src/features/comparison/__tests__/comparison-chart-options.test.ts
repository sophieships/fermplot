import { describe, expect, it } from 'vitest';
import type { RunComparisonMetric } from '@/lib/validation/runs.schema';
import { metricLabel } from '../lib/comparison-chart-options';

function metric(overrides: Partial<RunComparisonMetric> = {}): RunComparisonMetric {
  return {
    variable_name: 'AGITATION',
    variable_display_name: 'Agitation (RPM)',
    units: ['RPM'],
    run_ids: [],
    ...overrides,
  };
}

describe('metricLabel', () => {
  it('does not repeat a unit the CSV column name already carried', () => {
    // #537: the compare metric chips and the small-multiple panel subtitles both read
    // `Agitation (RPM) (RPM)`.
    expect(metricLabel(metric())).toBe('Agitation (RPM)');
  });

  it('still appends the unit to a name that does not carry it', () => {
    expect(metricLabel(metric({ variable_display_name: 'Agitation' }))).toBe('Agitation (RPM)');
  });

  it('lists every unit when runs disagree on the symbol', () => {
    // The name's `(RPM)` is one of this metric's own units, so the joined list replaces it
    // rather than being printed after it.
    expect(metricLabel(metric({ units: ['RPM', '1/min'] }))).toBe('Agitation (RPM, 1/min)');
  });

  it('leaves a unitless metric as its bare name', () => {
    expect(metricLabel(metric({ variable_display_name: 'pH', units: [] }))).toBe('pH');
  });
});
