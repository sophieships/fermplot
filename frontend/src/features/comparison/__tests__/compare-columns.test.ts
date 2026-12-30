import { describe, expect, it } from 'vitest';
import {
  columnHeaderText,
  columnKey,
  defaultSummaryColumns,
  parseCompareColumns,
  serializeCompareColumns,
} from '../lib/compare-summary';

describe('columnHeaderText', () => {
  it('reads as plain words, statistic first and unit in brackets', () => {
    expect(columnHeaderText('Titer', 'g/L', { metricCode: 'titer', aggregation: 'last' })).toBe(
      'Final Titer (g/L)'
    );
  });

  it('shows no unit for a metric that has none by nature', () => {
    expect(columnHeaderText('pH', null, { metricCode: 'ph', aggregation: 'max' })).toBe('Max pH');
  });

  it('states the hour an `at t` column is read at', () => {
    expect(
      columnHeaderText('Titer', 'g/L', { metricCode: 'titer', aggregation: 'at_t', atHours: 10.2 })
    ).toBe('Titer at 10.2 h (g/L)');
  });

  it.each([
    [48, 'Titer 48 h after induction (g/L)'],
    [-2, 'Titer 2 h before induction (g/L)'],
  ])('measures hour %s of an `at t` column from the anchor event', (atHours, header) => {
    const column = { metricCode: 'titer', aggregation: 'at_t' as const, atHours };
    expect(columnHeaderText('Titer', 'g/L', column, 'induction')).toBe(header);
  });
});

describe('compare columns in the URL', () => {
  it('round-trips through `?cols=`', () => {
    const columns = [
      { metricCode: 'titer', aggregation: 'last' as const },
      { metricCode: 'ph', aggregation: 'at_t' as const, atHours: 10 },
      { metricCode: 'ph', aggregation: 'at_t' as const, atHours: 10.2 },
    ];

    expect(serializeCompareColumns(columns)).toBe('titer:last,ph:at_t:10,ph:at_t:10.2');
    expect(parseCompareColumns(serializeCompareColumns(columns))).toEqual(columns);
  });

  it('drops an entry it cannot read rather than failing the page', () => {
    expect(parseCompareColumns('titer:last,ph:nonsense,,od_600:max')).toEqual([
      { metricCode: 'titer', aggregation: 'last' },
      { metricCode: 'od_600', aggregation: 'max' },
    ]);
  });

  it('de-duplicates, so a link naming a column twice adds it once', () => {
    expect(parseCompareColumns('titer:last,titer:last')).toHaveLength(1);
  });

  it('keys an `at t` column by its hour, so two of them are two columns', () => {
    expect(columnKey({ metricCode: 'ph', aggregation: 'at_t', atHours: 24 })).not.toBe(
      columnKey({ metricCode: 'ph', aggregation: 'at_t', atHours: 48 })
    );
  });

  it('opens on the first few plotted metrics at their last value', () => {
    expect(defaultSummaryColumns(['a', 'b', 'c', 'd'])).toEqual([
      { metricCode: 'a', aggregation: 'last' },
      { metricCode: 'b', aggregation: 'last' },
      { metricCode: 'c', aggregation: 'last' },
    ]);
  });
});
