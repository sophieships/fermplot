import { describe, expect, it } from 'vitest';
import { formatRawUnitSymbols, formatUnitSymbol } from '../units';

describe('formatUnitSymbol', () => {
  it('restores the degree sign a CSV header could not type', () => {
    for (const raw of ['C', 'degC', 'deg C', 'Celsius']) {
      expect(formatUnitSymbol(raw)).toBe('°C');
    }
    expect(formatUnitSymbol('degF')).toBe('°F');
  });

  it('renders an ASCII product as a multiplication dot', () => {
    expect(formatUnitSymbol('mmol/L*hr')).toBe('mmol/L·hr');
  });

  it('leaves anything else exactly as the file wrote it', () => {
    // Units are created from CSV headers, not seeded from a catalog. Rewriting g/L/h into
    // some canonical form would state a unit the upload never claimed.
    expect(formatUnitSymbol('g/L/h')).toBe('g/L/h');
    expect(formatUnitSymbol('AU')).toBe('AU');
  });

  it('has no symbol to show for an absent one', () => {
    expect(formatUnitSymbol(null)).toBeNull();
    expect(formatUnitSymbol(undefined)).toBeNull();
    expect(formatUnitSymbol('   ')).toBeNull();
  });
});

describe('formatRawUnitSymbols', () => {
  it('formats and de-duplicates the symbols a column carried', () => {
    expect(formatRawUnitSymbols(['C', 'degC', 'g/L'])).toBe('°C, g/L');
  });

  it('reports nothing for a column that carried no unit at all', () => {
    expect(formatRawUnitSymbols([])).toBeNull();
    expect(formatRawUnitSymbols(['', '  '])).toBeNull();
  });
});
