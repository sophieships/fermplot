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
  valueAtHours,
  variablePoints,
} from '../lib/run-panel-data';

function variable(overrides: Partial<RunDataVariable> = {}): RunDataVariable {
  return {
    variable_name: 'ph',
    variable_display_name: 'Acidity (pH)',
    unit: null,
    times: [0, 6, 12],
    values: [7.1, 7, 6.9],
    ...overrides,
  } as RunDataVariable;
}

function response(overrides: Partial<RunDataResponse> = {}): RunDataResponse {
  return {
    run_id: 'run-1',
    run_name: 'run_1001_clean',
    unified_time: [0, 6, 12],
    variables: [variable()],
    ...overrides,
  } as RunDataResponse;
}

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

  // This used to be `Math.min(...times)`, which throws RangeError past ~125k arguments --
  // above the per-panel boundary, so the whole tab went, for exactly the runs with the
  // most data in them.
  it('reads the domain of a run too long to spread onto the stack', () => {
    const unified_time = Array.from({ length: 200_000 }, (_, index) => index * 0.01);

    expect(sharedXDomain(response({ unified_time, variables: [] }))).toEqual([0, 199_999 * 0.01]);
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
    // An assay panel has no continuous series to decimate, so "extrema preserved" would be
    // a claim about a process that never ran.
    expect(panelFootnote(undefined, 14)).toBe('showing 14 assay points · offline, no downsampling');
  });
});

describe('valueAtHours', () => {
  const points: [number, number | null][] = [
    [0, 10],
    [6, 20],
    [12, 30],
  ];

  it('takes the nearest recorded sample, never an interpolation', () => {
    // Rule 1: a hover card is exactly where a made-up number between two readings would
    // be believed.
    expect(valueAtHours(points, 6.4)).toBe(20);
    expect(valueAtHours(points, 11)).toBe(30);
  });

  it('reports a gap as a gap', () => {
    expect(valueAtHours([[0, null]], 0)).toBeNull();
  });

  it('has nothing to report for an empty series', () => {
    expect(valueAtHours([], 5)).toBeNull();
  });
});

describe('assayPointsByMetric', () => {
  const sample = { id: 's1', sample_time_hours: 6 } as SampleRead;
  const untimed = { id: 's2', sample_time_hours: null } as SampleRead;
  const result = (overrides: Partial<AssayResultRead>) =>
    ({
      id: 'r1',
      sample_id: 's1',
      metric_code: 'od_600',
      value_numeric: 4.2,
      quality: 'good',
      ...overrides,
    }) as AssayResultRead;

  it('keys results by the metric they measured, in time order', () => {
    const byMetric = assayPointsByMetric(
      [result({ id: 'r2', value_numeric: 1 }), result({ id: 'r1' })],
      [sample]
    );

    expect(byMetric.get('od_600')).toHaveLength(2);
  });

  it('drops a result whose sample has no elapsed time', () => {
    // A sample timed by wall clock alone cannot be placed on an elapsed-hours axis, and a
    // guessed position is a marker on the wrong part of the curve.
    const byMetric = assayPointsByMetric([result({ sample_id: 's2' })], [untimed]);

    expect(byMetric.size).toBe(0);
  });

  it('drops a result with no numeric value', () => {
    const byMetric = assayPointsByMetric([result({ value_numeric: null })], [sample]);

    expect(byMetric.size).toBe(0);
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
        [
          phase({
            start_time_hours: null,
            end_time_hours: null,
            start_ts_utc: '2026-08-17T12:00:00Z',
          }),
        ],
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
    // Overlay's whole value is two curves read against each other; a third scale in the
    // gutter is what the panel grid replaced.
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
