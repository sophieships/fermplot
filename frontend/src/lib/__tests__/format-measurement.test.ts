import { describe, expect, it } from 'vitest';
import {
  formatElapsedHours,
  formatMeasurement,
  formatMeasurementValue,
  NO_VALUE,
} from '../format-measurement';

describe('formatMeasurementValue', () => {
  // The precision table from #565. Four significant figures, trailing zeros
  // gone, and exponent notation only outside the band process data lives in.
  it.each([
    [0.00012, '1.2e-4'],
    [0.1234567, '0.1235'],
    [18.42, '18.42'],
    [1234.5, '1235'],
    [1e7, '1.0e7'],
  ])('formats %p as %s', (value, expected) => {
    expect(formatMeasurementValue(value)).toBe(expected);
  });

  it.each([
    [0, '0'],
    // The two ends of the decimal band: 1e-3 is inside it, 1e6 is not.
    [0.001, '0.001'],
    // Rounded to four figures first, so the top of the band reads as a decimal
    // rather than crossing into exponent form.
    [999999, '1000000'],
    [1e6, '1.0e6'],
    [-0.00012, '-1.2e-4'],
    [-18.425, '-18.43'],
    // A float that arrived from the wire with its binary tail showing.
    [18.420000000000002, '18.42'],
    [100, '100'],
    [7, '7'],
  ])('formats the edge case %p as %s', (value, expected) => {
    expect(formatMeasurementValue(value)).toBe(expected);
  });

  it.each([
    [null],
    [undefined],
    [Number.NaN],
    [Number.POSITIVE_INFINITY],
  ])('prints %p as the no-value dash', (value) => {
    expect(formatMeasurementValue(value)).toBe(NO_VALUE);
  });

  it('never uses exponent notation inside the decimal band', () => {
    for (const value of [0.001, 0.5, 12.5, 999.9, 12345, 999999]) {
      expect(formatMeasurementValue(value)).not.toContain('e');
    }
  });

  it('keeps at most four significant figures', () => {
    // Not `12345`: four figures is the promise, so the fifth is rounded away
    // rather than shown.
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

describe('formatElapsedHours', () => {
  it.each([
    [186, 't = 186.0 h'],
    [0, 't = 0.0 h'],
    [18.46, 't = 18.5 h'],
  ])('formats %p hours as %s', (hours, expected) => {
    expect(formatElapsedHours(hours)).toBe(expected);
  });

  it('prints a missing time as the no-value dash', () => {
    expect(formatElapsedHours(null)).toBe(NO_VALUE);
  });
});
