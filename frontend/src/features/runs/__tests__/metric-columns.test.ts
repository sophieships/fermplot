import { describe, expect, it } from 'vitest';
import {
  decimalsForColumn,
  metricColumnKey,
  parseMetricColumns,
  serialiseMetricColumns,
} from '../lib/metric-columns';

describe('parseMetricColumns', () => {
  it('reads code and aggregation pairs', () => {
    expect(parseMetricColumns(['titer:last', 'viable_cell_density:max'])).toEqual([
      { code: 'titer', aggregation: 'last' },
      { code: 'viable_cell_density', aggregation: 'max' },
    ]);
  });

  it.each(['titer', 'titer:median', ':last', ''])('drops %s instead of failing', (value) => {
    expect(parseMetricColumns([value])).toEqual([]);
  });

  it('keeps a metric twice under two different aggregations', () => {
    expect(parseMetricColumns(['titer:last', 'titer:max'])).toHaveLength(2);
  });

  it('drops an exact repeat', () => {
    expect(parseMetricColumns(['titer:last', 'titer:last'])).toHaveLength(1);
  });

  it('stops at the request cap the server enforces', () => {
    const many = Array.from({ length: 12 }, (_, index) => `metric_${index}:last`);
    expect(parseMetricColumns(many)).toHaveLength(6);
  });

  it('round-trips through the URL form', () => {
    const columns = parseMetricColumns(['titer:last', 'do:mean']);
    expect(parseMetricColumns(serialiseMetricColumns(columns))).toEqual(columns);
    expect(metricColumnKey(columns[0])).toBe('titer:last');
  });
});

describe('decimalsForColumn', () => {
  it.each([
    [[14.82, 13.94, 9.12, 4.02], 2],
    [[24.6, 22.8, 18.4, 4.1], 1],
    [[0.117, 0.083], 3],
    [[1104.2, 980.1], 0],
    [[7, 12], 0],
  ])('gives %s %i decimals', (values, expected) => {
    expect(decimalsForColumn(values)).toBe(expected);
  });

  it('never prints more precision than the data carries', () => {
    expect(decimalsForColumn([24.6, 22.8])).toBe(1);
    expect(decimalsForColumn([24.65, 22.8])).toBe(2);
  });

  it('falls back to two decimals when the page has no figures at all', () => {
    expect(decimalsForColumn([])).toBe(2);
  });
});
