import { describe, expect, it } from 'vitest';
import { formatCount, formatFileSize } from '../format-number';

describe('formatCount', () => {
  it.each([
    [0, '0'],
    [-0, '0'],
    [999, '999'],
    [1000, '1,000'],
    [1234567, '1,234,567'],
    [-1234, '-1,234'],
  ])('formats %p as %s in en-GB', (value, expected) => {
    expect(formatCount(value)).toBe(expected);
  });

  it('formats in the locale it is given', () => {
    expect(formatCount(1234567, 'de-DE')).toBe('1.234.567');
  });
});

describe('formatFileSize', () => {
  it.each([
    [0, '0 B'],
    [1023, '1,023 B'],
    [1024, '1.0 KiB'],
    [1536, '1.5 KiB'],
    [10239, '10 KiB'],
    [10240, '10 KiB'],
    [4096, '4.0 KiB'],
    [1048575, '1.0 MiB'],
    [1048576, '1.0 MiB'],
    [16777216, '16 MiB'],
    [52428800, '50 MiB'],
    [1073741823, '1.0 GiB'],
    [1073741824, '1.0 GiB'],
    [2147483648, '2.0 GiB'],
    [1099511627776, '1,024 GiB'],
  ])('formats %p bytes as %s', (bytes, expected) => {
    expect(formatFileSize(bytes)).toBe(expected);
  });
});
