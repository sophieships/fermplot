import { describe, expect, it } from 'vitest';
import type { ProcessPhase, RunDataResponse, RunDataVariable } from '@/lib/validation/runs.schema';
import type { AssayResultRead, SampleRead } from '@/lib/validation/samples.schema';
import {
  assayPointsByMetric,
  formatHourRange,
  overlayAxisGroup,
  panelFootnote,
  plottableMetrics,
  productionBand,
  sharedXDomain,
  variableChartSeries,
  variableFlaggedPoints,
  variablePoints,
} from '../lib/run-panel-data';

function variable(overrides: Partial<RunDataVariable> = {}): RunDataVariable {
  return {
    series_id: 'ph',
    variable_name: 'ph',
    variable_display_name: 'Acidity (pH)',
    unit: null,
    times: [0, 6, 12],
    values: [7.1, 7, 6.9],
    qualities: ['good', 'good', 'good'],
    median_interval_hours: 6,
    gap_after: [false, false, false],
    ...overrides,
  } as RunDataVariable;
}

function response(overrides: Partial<RunDataResponse> = {}): RunDataResponse {
  return {
    run_id: 'run-1',
    samples: [],
    assay_results: [],
    sample_total: 0,
    assay_result_total: 0,
    events: [],
    phases: [],
    metric_definitions: [],
    unified_time: [0, 6, 12],
    variables: [variable()],
    quality_filter: ['good', 'suspect'],
    ...overrides,
  } as RunDataResponse;
}

describe('variableFlaggedPoints', () => {
  it('pairs each flagged point with its own time, value and quality', () => {
    expect(
      variableFlaggedPoints(variable({ qualities: ['good', 'suspect', 'bad'] }))
    ).toEqual([
      { hours: 6, value: 7, quality: 'suspect' },
      { hours: 12, value: 6.9, quality: 'bad' },
    ]);
  });

  it('has nothing to mark where a flagged point has no value to plot', () => {
    expect(
      variableFlaggedPoints(
        variable({ values: [7.1, null, 6.9], qualities: ['good', 'suspect', 'good'] })
      )
    ).toEqual([]);
  });
});

function phase(overrides: Partial<ProcessPhase> = {}): ProcessPhase {
  return {
    id: 'phase-1',
    run_id: 'run-1',
    phase_type: 'production',
    start_time_hours: 12,
    end_time_hours: 48,
    ...overrides,
  } as ProcessPhase;
}

describe('sharedXDomain', () => {
  it('takes the unified axis the server sent', () => {
    expect(sharedXDomain(response({ unified_time: [0, 6, 312] }))).toEqual([0, 312]);
  });

  it('falls back to the variables when there is no unified axis', () => {
    expect(sharedXDomain(response({ unified_time: [] }))).toEqual([0, 12]);
  });

  it('is null for a run with no plottable point at all', () => {
    expect(sharedXDomain(response({ unified_time: [], variables: [] }))).toBeNull();
  });

  it('reads the domain of a run too long to spread onto the stack', () => {
    const unified_time = Array.from({ length: 200_000 }, (_, index) => index * 0.01);

    expect(sharedXDomain(response({ unified_time, variables: [] }))).toEqual([
      0,
      199_999 * 0.01,
    ]);
  });
});

describe('panelFootnote', () => {
  it('says what was decimated, and that the extrema survived', () => {
    const footnote = panelFootnote(
      variable({ times: [0, 6], values: [1, 2], downsampled: true, original_point_count: 5214 }),
      0
    );

    expect(footnote).toBe('showing 2 of 5,214 points · extrema preserved');
  });

  it('claims nothing about decimation when the server did none', () => {
    expect(panelFootnote(variable(), 0)).toBe('showing 3 points');
  });

  it('says an offline metric was never a curve', () => {
    expect(panelFootnote(undefined, 14)).toBe(
      'showing 14 assay points · offline, no downsampling'
    );
  });
});

describe('variableChartSeries', () => {
  it('keeps stored observations separate from its null break and gap span', () => {
    const series = variableChartSeries(
      variable({
        times: [0, 1, 7],
        values: [1, 2, 3],
        gap_after: [false, true, false],
      })
    );

    expect(series.points).toEqual([
      [0, 1],
      [1, 2],
      [7, null],
      [7, 3],
    ]);
    expect(series.gapSpans).toEqual([{ from: 1, to: 7 }]);
    expect(variablePoints(variable({ times: [0, 1, 7], values: [1, 2, 3] }))).toEqual([
      [0, 1],
      [1, 2],
      [7, 3],
    ]);
  });
});

describe('assayPointsByMetric', () => {
  const sample = { id: 's1', sample_time_hours: 6 } as SampleRead;
  const untimed = { id: 's2', sample_time_hours: null } as SampleRead;
  const axis = (unit: string | null) => [{ code: 'od_600', unit }];
  const result = (overrides: Partial<AssayResultRead>) =>
    ({
      id: 'r1',
      sample_id: 's1',
      metric_code: 'od_600',
      value_numeric: 4.2,
      unit_symbol: 'g/L',
      canonical_value_numeric: 4.2,
      canonical_unit_symbol: 'g/L',
      canonical_status: 'converted',
      quality: 'good',
      ...overrides,
    }) as AssayResultRead;

  it('keys results by the metric they measured, in time order', () => {
    const overlay = assayPointsByMetric(
      [result({ id: 'r2', value_numeric: 1 }), result({ id: 'r1' })],
      [sample],
      axis('g/L')
    );

    expect(overlay.pointsByMetric.get('od_600')).toHaveLength(2);
  });

  it('drops a result whose sample has no elapsed time', () => {
    const overlay = assayPointsByMetric([result({ sample_id: 's2' })], [untimed], axis('g/L'));

    expect(overlay.pointsByMetric.size).toBe(0);
  });

  it('drops a result with no numeric value', () => {
    const overlay = assayPointsByMetric([result({ value_numeric: null })], [sample], axis('g/L'));

    expect(overlay.pointsByMetric.size).toBe(0);
  });

  it('plots the canonical value and keeps the reported one as provenance', () => {
    const overlay = assayPointsByMetric(
      [
        result({
          value_numeric: 1000,
          unit_symbol: 'mg/L',
          canonical_value_numeric: 1,
          canonical_unit_symbol: 'g/L',
          canonical_status: 'converted',
        }),
      ],
      [sample],
      axis('g/L')
    );

    expect(overlay.pointsByMetric.get('od_600')).toEqual([
      {
        hours: 6,
        value: 1,
        unit: 'g/L',
        quality: 'good',
        reported: { value: 1000, unit: 'mg/L' },
      },
    ]);
    expect(overlay.excluded).toEqual([]);
  });

  it('plots a result with no canonical unit reporting the axis unit as reported', () => {
    const overlay = assayPointsByMetric(
      [
        result({
          value_numeric: 7,
          unit_symbol: 'AU/mL',
          canonical_value_numeric: null,
          canonical_unit_symbol: null,
          canonical_status: 'no_canonical_unit',
        }),
      ],
      [sample],
      axis('AU/mL')
    );

    expect(overlay.pointsByMetric.get('od_600')).toEqual([
      {
        hours: 6,
        value: 7,
        unit: 'AU/mL',
        quality: 'good',
        reported: { value: 7, unit: 'AU/mL' },
      },
    ]);
    expect(overlay.excluded).toEqual([]);
  });

  it('excludes a result with no canonical unit whose unit is not the axis unit', () => {
    const overlay = assayPointsByMetric(
      [
        result({
          value_numeric: 1000,
          unit_symbol: 'mg/L',
          canonical_value_numeric: null,
          canonical_unit_symbol: null,
          canonical_status: 'no_canonical_unit',
        }),
      ],
      [sample],
      axis('g/L')
    );

    expect(overlay.pointsByMetric.size).toBe(0);
    expect(overlay.excluded).toEqual([
      { metricCode: 'od_600', reason: 'axis_unit_mismatch', count: 1, unitSymbols: ['mg/L'] },
    ]);
  });

  it('excludes a canonical value whose unit is not the one the axis states', () => {
    const overlay = assayPointsByMetric(
      [
        result({
          value_numeric: 1000,
          unit_symbol: 'mg/L',
          canonical_value_numeric: 1,
          canonical_unit_symbol: 'g/L',
          canonical_status: 'converted',
        }),
      ],
      [sample],
      axis('RPM')
    );

    expect(overlay.pointsByMetric.size).toBe(0);
    expect(overlay.excluded).toEqual([
      { metricCode: 'od_600', reason: 'axis_unit_mismatch', count: 1, unitSymbols: ['mg/L'] },
    ]);
  });

  it('gives a result that reports no unit its own reason', () => {
    const overlay = assayPointsByMetric(
      [
        result({
          value_numeric: 7,
          unit_symbol: null,
          canonical_value_numeric: null,
          canonical_unit_symbol: null,
          canonical_status: 'no_canonical_unit',
        }),
      ],
      [sample],
      axis('g/L')
    );

    expect(overlay.pointsByMetric.size).toBe(0);
    expect(overlay.excluded).toEqual([
      { metricCode: 'od_600', reason: 'no_reported_unit', count: 1, unitSymbols: [] },
    ]);
  });

  it('excludes a result the backend could not convert, and counts it by metric and unit', () => {
    const overlay = assayPointsByMetric(
      [
        result({
          id: 'r3',
          unit_symbol: 'RPM',
          canonical_value_numeric: null,
          canonical_unit_symbol: null,
          canonical_status: 'unconvertible',
        }),
        result({ id: 'r4' }),
      ],
      [sample],
      axis('g/L')
    );

    expect(overlay.pointsByMetric.get('od_600')).toHaveLength(1);
    expect(overlay.excluded).toEqual([
      { metricCode: 'od_600', reason: 'unconvertible', count: 1, unitSymbols: ['RPM'] },
    ]);
  });
});

describe('productionBand', () => {
  it('bands production and nothing else', () => {
    expect(productionBand([phase({ phase_type: 'batch' }), phase()], null)).toEqual({
      from: 12,
      to: 48,
    });
  });

  it('converts a wall-clock phase against the run’s own start', () => {
    const start = Date.UTC(2026, 7, 17, 0, 0, 0);
    const band = productionBand(
      [
        phase({
          start_time_hours: null,
          end_time_hours: null,
          start_ts_utc: new Date(start + 12 * 3_600_000).toISOString(),
          end_ts_utc: new Date(start + 48 * 3_600_000).toISOString(),
        }),
      ],
      start
    );

    expect(band).toEqual({ from: 12, to: 48 });
  });

  it('draws no band at a guessed origin', () => {
    expect(
      productionBand(
        [phase({ start_time_hours: null, end_time_hours: null, start_ts_utc: '2026-08-17T12:00:00Z' })],
        null
      )
    ).toBeNull();
  });

  it('has nothing to draw for a run with no phases', () => {
    expect(productionBand(undefined, null)).toBeNull();
    expect(productionBand([], null)).toBeNull();
  });
});

describe('overlayAxisGroup', () => {
  const ph = variable({ variable_name: 'ph', unit: null });
  const dissolvedOxygen = variable({ variable_name: 'do', unit: '%' });
  const yieldPercent = variable({ variable_name: 'yield', unit: '%' });
  const weight = variable({ variable_name: 'vessel_weight', unit: 'kg' });

  it('takes the first two units, in chip order', () => {
    const group = overlayAxisGroup([ph, dissolvedOxygen, yieldPercent, weight]);

    expect(group.axes.map((axis) => axis.map((v) => v.variable_name))).toEqual([
      ['ph'],
      ['do', 'yield'],
    ]);
  });

  it('names what the one axis group could not take', () => {
    const group = overlayAxisGroup([ph, dissolvedOxygen, weight]);

    expect(group.leftBehind.map((v) => v.variable_name)).toEqual(['vessel_weight']);
  });

  it('leaves nothing behind when there are only two units', () => {
    expect(overlayAxisGroup([ph, dissolvedOxygen]).leftBehind).toEqual([]);
  });
});

describe('plottableMetrics', () => {
  it('takes the category from the reference, and Other when it is unknown', () => {
    const metrics = plottableMetrics(
      [variable(), variable({ variable_name: 'made_up' })],
      [{ code: 'ph', measurement_category: 'process_variable' }]
    );

    expect(metrics[0].category).toBe('process_variable');
    expect(metrics[1].category).toBeNull();
  });
});

describe('variablePoints and formatHourRange', () => {
  it('pairs each time with its value, gaps included', () => {
    expect(variablePoints(variable({ times: [0, 6], values: [1, null] }))).toEqual([
      [0, 1],
      [6, null],
    ]);
  });

  it('states a span the way the grid footnote does', () => {
    expect(formatHourRange([0, 311.6])).toBe('0–312 h');
  });
});
