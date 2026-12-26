import { describe, expect, it } from 'vitest';
import { limitComparisons } from '../compare-decimal';
import {
  comparisonFormatter,
  formatColumnValue,
  formatElapsedHours,
  formatMeasurement,
  formatMeasurementBounds,
  formatMeasurementValue,
  NO_VALUE,
  printsComparison,
} from '../format-measurement';

describe('formatMeasurementValue', () => {
  it.each([
    [0.00012, '1.2e-4'],
    [0.1234567, '0.1235'],
    [18.42, '18.42'],
    [1234.5, '1235'],
    [1e7, '1.0e7'],
    [Number.MAX_VALUE, '1.7976931348623157e308'],
    [-Number.MAX_VALUE, '-1.7976931348623157e308'],
    [0, '0'],
    [0.001, '0.001'],
    [999999, '1000000'],
    [1e6, '1.0e6'],
    [-0.00012, '-1.2e-4'],
    [-18.425, '-18.43'],
    [18.420000000000002, '18.42'],
    [100, '100'],
    [7, '7'],
  ])('formats %p as %s', (value, expected) => {
    expect(formatMeasurementValue(value)).toBe(expected);
  });

  it.each([[null], [undefined], [Number.NaN], [Number.POSITIVE_INFINITY]])(
    'prints %p as the no-value dash',
    (value) => {
      expect(formatMeasurementValue(value)).toBe(NO_VALUE);
    }
  );

  it('never uses exponent notation inside the decimal band', () => {
    for (const value of [0.001, 0.5, 12.5, 999.9, 12345, 999999]) {
      expect(formatMeasurementValue(value)).not.toContain('e');
    }
  });

  it('keeps at most four significant figures', () => {
    expect(formatMeasurementValue(12345)).toBe('12350');
  });
});

describe('formatMeasurement', () => {
  it('appends the unit', () => {
    expect(formatMeasurement(18.42, 'g/L')).toBe('18.42 g/L');
    expect(formatMeasurement(0.00012, '×10⁶ cells/mL')).toBe('1.2e-4 ×10⁶ cells/mL');
  });

  it.each([[null], [undefined], ['']])('omits an absent unit (%p)', (unit) => {
    expect(formatMeasurement(18.42, unit)).toBe('18.42');
  });

  it('does not put a unit on a missing value', () => {
    expect(formatMeasurement(null, 'g/L')).toBe(NO_VALUE);
  });
});

describe('formatMeasurementBounds', () => {
  it.each([
    [0.0009999999, 0.0010000001, ['9.999999e-4', '0.001000000']],
    [-0.0010000001, -0.0009999999, ['-0.001000000', '-9.999999e-4']],
    [999999.96, 1000000.04, ['999999.96', '1.0e6']],
    [1.00001, 1.00002, ['1.00001', '1.00002']],
    [0.001, 0.002, ['0.001000', '0.002000']],
    [5, 5, ['5.000', '5.000']],
    [Number.MIN_VALUE, 2 * Number.MIN_VALUE, ['5.0e-324', '1.0e-323']],
    [0.3, 0.30000000000000004, ['0.3', '0.30000000000000004']],
    [9.94e-7, 9.940000000000001e-7, ['9.94e-7', '9.940000000000001e-7']],
    [null, 0, [null, '0']],
    [0.5, null, ['0.5000', null]],
  ])('prints %p and %p as different numbers unless they are one', (lower, upper, printed) => {
    expect(formatMeasurementBounds(lower, upper)).toEqual(printed);
  });
});

describe('formatElapsedHours', () => {
  it.each([
    [186, '186.0 h'],
    [0, '0.0 h'],
    [18.46, '18.5 h'],
  ])('formats %p hours as %s', (hours, expected) => {
    expect(formatElapsedHours(hours)).toBe(expected);
  });

  it('prints a missing time as the no-value dash', () => {
    expect(formatElapsedHours(null)).toBe(NO_VALUE);
  });
});

describe('formatColumnValue', () => {
  it.each([
    [-0.49999, 0, '-0.5'],
    [0.0123, 1, '0.01'],
    [0, 2, '0.00'],
    [4.1234, 1, '4.1'],
    [999.96, 1, '1000'],
    [123.456, 2, '123.5'],
    [2.5e-7, 2, '2.5e-7'],
  ])('prints %p in a column of %p decimals as %p', (value, decimals, text) => {
    expect(formatColumnValue(value, decimals)).toBe(text);
  });
});

describe('comparisonFormatter', () => {
  const order = (left: number, right: number) => ({
    values: [left, right],
    compare: (a: number, b: number) => Math.sign(a - b),
  });
  const printed = (left: number, right: number) => {
    const format = comparisonFormatter([order(left, right)]);
    return [format(left), format(right)];
  };

  it.each([
    [12.26, 13.4, '12.26', '13.4'],
    [1234.51, 1234.52, '1234.51', '1234.52'],
    [-0.121544, -0.12154, '-0.121544', '-0.12154'],
    [1.00004e-7, 1e-7, '1.00004e-7', '1.0e-7'],
    [1234566.5, 1234567, '1.2345665e6', '1.234567e6'],
    [7, 7, '7', '7'],
    [10.1234567890123, 10.12345678901229, '10.1234567890123', '10.12345678901229'],
    [0.1 + 0.2, 0.3, '0.30000000000000004', '0.3'],
    [1e-7, 1.0000000000000001e-7, '1.0e-7', '1.0000000000000001e-7'],
  ])('keeps the order of %p and %p', (left, right, leftText, rightText) => {
    expect(printed(left, right)).toEqual([leftText, rightText]);
  });

  it.each([
    [
      [9.939999999999997e-7, 9.94e-7, 9.940000000000001e-7],
      ['9.939999999999997e-7', '9.94e-7', '9.940000000000001e-7'],
    ],
    [
      [-9.940000000000001e-7, -9.94e-7, -9.939999999999997e-7],
      ['-9.940000000000001e-7', '-9.94e-7', '-9.939999999999997e-7'],
    ],
    [
      [2.2999999999999998e22, 2.3e22, 2.3000000000000006e22],
      ['2.2999999999999998e22', '2.3e22', '2.3000000000000006e22'],
    ],
    [
      [0.0009999999999999998, 0.001, 0.0010000000000000002],
      ['9.999999999999998e-4', '0.001', '0.0010000000000000002'],
    ],
    [
      [999999.9999999999, 1000000, 1000000.0000000001],
      ['999999.9999999999', '1.0e6', '1.0000000000000001e6'],
    ],
    [
      [0.29999999999999993, 0.3, 0.30000000000000004],
      ['0.2999999999999999', '0.3', '0.30000000000000004'],
    ],
  ])('prints the nearest numbers %p on their sides of the middle one', (values, texts) => {
    const [below, middle, above] = values;
    const format = comparisonFormatter([
      order(below, middle),
      order(middle, above),
      ...limitComparisons(values, { upper: middle }),
    ]);
    expect(values.map((value) => format(value))).toEqual(texts);
  });

  it('leaves values outside the comparisons at four figures', () => {
    const format = comparisonFormatter([order(1234.51, 1234.52)]);
    expect(format(1234.53, 'g/L')).toBe('1235 g/L');
    expect(format(null, 'g/L')).toBe(NO_VALUE);
  });

  it.each([
    [12.344, 12.341, 0, '12.34', '12.34', true],
    [12.344, 12.341, 1, '12.344', '12.341', true],
    [12.341, 12.344, 1, '12.34', '12.34', false],
  ])(
    'prints %p and %p for a decision of %p',
    (left, right, decided, leftText, rightText, shown) => {
      const decision = {
        values: [left, right],
        compare: (a: number, b: number) => Number(a > b),
        decided,
      };
      const format = comparisonFormatter([decision]);
      expect([format(left), format(right)]).toEqual([leftText, rightText]);
      expect(printsComparison(format, decision)).toBe(shown);
    }
  );
});
