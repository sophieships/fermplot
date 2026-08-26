import { describe, expect, it } from 'vitest';
import {
  filterMetrics,
  groupMetricsByCategory,
  metricNameWithoutUnit,
  type PlottableMetric,
} from '../lib/plottable-metrics';

function metric(overrides: Partial<PlottableMetric> = {}): PlottableMetric {
  return { code: 'ph', name: 'Acidity', unit: null, category: 'process_variable', ...overrides };
}

describe('metricNameWithoutUnit', () => {
  it('drops the unit the ingest wrote into the name', () => {
    // The panel header puts the unit in its own mono slot, so the raw name would read
    // "Product Concentration (g/L) g/L" — one fact, twice, in two typefaces.
    expect(metricNameWithoutUnit('Product Concentration (g/L)', 'g/L')).toBe(
      'Product Concentration'
    );
  });

  it('compares the two after normalising, so (C) and °C are one unit', () => {
    expect(metricNameWithoutUnit('Temperature (C)', 'C')).toBe('Temperature');
  });

  // An ingest that headed the column with the unit and nothing else. Stripping it leaves
  // no name at all, and an unnamed chip beside an unnamed panel is worse than one fact
  // printed twice -- the raw name at least says which curve this is.
  it('keeps the raw name when the name is nothing but its unit', () => {
    expect(metricNameWithoutUnit('(g/L)', 'g/L')).toBe('(g/L)');
    expect(metricNameWithoutUnit('  (C)  ', 'C')).toBe('  (C)  ');
  });

  it('keeps a parenthesis that is not the unit', () => {
    // 600nm is not what an optical density is measured in; it is part of what it is.
    expect(metricNameWithoutUnit('Optical Density (600nm)', null)).toBe('Optical Density (600nm)');
    expect(metricNameWithoutUnit('Optical Density (600nm)', 'AU')).toBe('Optical Density (600nm)');
  });

  it('leaves a name that never carried its unit alone', () => {
    expect(metricNameWithoutUnit('Dissolved Oxygen', '%')).toBe('Dissolved Oxygen');
  });
});

describe('groupMetricsByCategory', () => {
  it('lists curves before points before arithmetic, and drops empty groups', () => {
    const groups = groupMetricsByCategory([
      metric({ code: 'ivcd', category: 'calculated' }),
      metric({ code: 'od_600', category: 'offline_assay' }),
      metric({ code: 'ph', category: 'process_variable' }),
    ]);

    expect(groups.map((group) => group.label)).toEqual([
      'Process variables',
      'Offline assays',
      'Calculated',
    ]);
  });

  it('files a metric the catalog read did not cover under Other', () => {
    // The catalog is a separate request; losing it must not empty the picker.
    const groups = groupMetricsByCategory([metric({ category: null })]);

    expect(groups).toEqual([{ label: 'Other', metrics: [metric({ category: null })] }]);
  });
});

describe('filterMetrics', () => {
  it('matches the name a reader knows and the code a column header carries', () => {
    const metrics = [metric({ code: 'ph', name: 'Acidity' }), metric({ code: 'do', name: 'DO' })];

    expect(filterMetrics(metrics, 'acid').map((entry) => entry.code)).toEqual(['ph']);
    expect(filterMetrics(metrics, 'ph').map((entry) => entry.code)).toEqual(['ph']);
  });

  it('returns everything for an empty box', () => {
    const metrics = [metric()];

    expect(filterMetrics(metrics, '   ')).toEqual(metrics);
  });
});
