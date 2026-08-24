import { describe, expect, it } from 'vitest';
import { formatMetricLabel, formatRawUnitSymbols, formatUnitSymbol } from '../units';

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

describe('formatMetricLabel', () => {
  it('appends the unit to a name that does not already carry it', () => {
    expect(formatMetricLabel('Dissolved Oxygen', '%')).toBe('Dissolved Oxygen (%)');
  });

  it('does not repeat a unit the CSV header already put in the name', () => {
    // #537: `Agitation (RPM) (RPM)` in the run-detail legend, the compare chips and the
    // compare grid subtitles.
    expect(formatMetricLabel('Agitation (RPM)', 'RPM')).toBe('Agitation (RPM)');
    expect(formatMetricLabel('Ammonia (mM)', 'mM')).toBe('Ammonia (mM)');
    expect(formatMetricLabel('Cell Diameter (um)', 'um')).toBe('Cell Diameter (um)');
  });

  it('matches the trailing group regardless of case or spacing', () => {
    // The mapped unit is the one that gets printed: it is what the metric is stored as,
    // where the name's parenthetical is only how one CSV header happened to spell it.
    expect(formatMetricLabel('Cell Diameter (uM)', 'um')).toBe('Cell Diameter (um)');
    expect(formatMetricLabel('Feed Rate ( mL/h )', 'mL/h')).toBe('Feed Rate (mL/h)');
  });

  it('keeps a parenthetical that is saying something other than the unit', () => {
    expect(formatMetricLabel('Feed A (bolus)', 'g/L')).toBe('Feed A (bolus) (g/L)');
    expect(formatMetricLabel('Off-gas CO2 (%)', 'g/L')).toBe('Off-gas CO2 (%) (g/L)');
  });

  it('only strips the trailing group, never one mid-name', () => {
    expect(formatMetricLabel('Glucose (HPLC) reading', 'g/L')).toBe('Glucose (HPLC) reading (g/L)');
  });

  it('leaves a name whose whole text is the unit intact', () => {
    expect(formatMetricLabel('(RPM)', 'RPM')).toBe('(RPM) (RPM)');
  });

  it('takes the array of units the comparison API returns', () => {
    expect(formatMetricLabel('Agitation (RPM)', ['RPM'])).toBe('Agitation (RPM)');
    expect(formatMetricLabel('Agitation (RPM)', ['RPM', 'rpm'])).toBe('Agitation (RPM, rpm)');
    expect(formatMetricLabel('Agitation', ['RPM', '1/min'])).toBe('Agitation (RPM, 1/min)');
  });

  it('returns the bare name when the metric carries no unit', () => {
    expect(formatMetricLabel('pH', null)).toBe('pH');
    expect(formatMetricLabel('pH', undefined)).toBe('pH');
    expect(formatMetricLabel('pH', '  ')).toBe('pH');
    expect(formatMetricLabel('Agitation (RPM)', [])).toBe('Agitation (RPM)');
  });
});
