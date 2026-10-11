import { describe, expect, it } from 'vitest';
import { formulaSafe } from '../csv-safety';

describe('formulaSafe', () => {
  // Same cases as backend/tests/test_csv_safety.py, so both guards agree.
  it.each([
    '=1+1',
    "+cmd|' /C calc'!A0",
    "-2+3+cmd|' /C calc'!A0",
    '@SUM(1:9)',
    '\t=1+1',
    ' =cmd',
    '\r=1+1',
    '-',
    '+',
    '\t-5',
    '\r+1',
    '\t0',
    '-1,000',
    '-inf',
  ])('prefixes %j', (value) => {
    expect(formulaSafe(value)).toBe(`'${value}`);
  });

  it.each([
    '-5',
    '-3.14',
    '+1',
    '+1e-3',
    '-1E5',
    '.5',
    '-.5',
    '0',
    'plain text',
    'pH = 7.0',
    'od600',
    '',
    ' ',
    '-5 ',
    ' -5',
  ])('leaves %j untouched', (value) => {
    expect(formulaSafe(value)).toBe(value);
  });

  it('prefixes formula-leading text and leaves numbers alone', () => {
    expect(formulaSafe('=SUM(A1:A9)')).toBe("'=SUM(A1:A9)");
    expect(formulaSafe('  @cmd')).toBe("'  @cmd");
    expect(formulaSafe('\t-5')).toBe("'\t-5");
    expect(formulaSafe('-1.5e3')).toBe('-1.5e3');
    expect(formulaSafe('+42')).toBe('+42');
    expect(formulaSafe('-inf')).toBe("'-inf");
    expect(formulaSafe('plain text')).toBe('plain text');
  });
});
