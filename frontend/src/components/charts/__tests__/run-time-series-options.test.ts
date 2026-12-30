import { describe, expect, it } from 'vitest';
import { makeAssay, makeSample } from '@/__tests__/fixtures/run';
import type { RunAssayResult, RunDataResponse } from '@/lib/api/endpoints/runs';
import type { SampleRead } from '@/lib/api/endpoints/samples';
import { assaySeriesForSnapshot } from '@/lib/assay-overlay';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
  fixtureRunReadFields,
} from '@/lib/validation/__tests__/series-fixtures';
import type { AxisId } from '@/lib/validation/plot-layout.schema';
import type { YAxisScale } from '../metric-panel-option';
import {
  buildRunAssayScatterSeries,
  buildRunFlaggedScatterSeries,
  buildRunTimeSeriesSeries,
  runTimeSeriesLogOmissions,
} from '../run-time-series-options';
import { defaultAxisAssignment } from './fixtures/axis-assignment';
import { TEST_CHART_THEME } from './fixtures/chart-theme';
import { fourUnitRun } from './fixtures/synthetic-runs';

function layoutFor(data: RunDataResponse) {
  return defaultAxisAssignment(data.variables);
}

const runData: RunDataResponse = {
  ...fixtureRunReadFields,
  run_id: 'run-1',
  downsampled: false,
  catalog_fingerprint: 'a'.repeat(64),
  data_revision: '0',
  origin_ts_utc: '2026-01-01T00:00:00Z',
  origin_kind: 'derived',
  samples: [],
  assay_results: [],
  sample_total: 0,
  assay_result_total: 0,
  assay_censored_results: [],
  assay_censored_total: 0,
  events: [],
  phases: [],
  metric_definitions: [],
  unified_time: [0, 1, 2],
  variables: [
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(undefined, { unit_symbol: 'AU' }),
      observation_origins: [0, 2].map((_, index) => fixtureOrigin(index)),
      series_id: 'OD600',
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      terminal_gap_reason: null,
      times: [0, 2],
      values: [0.1, 0.8],
      qualities: ['good', 'good'],
      median_interval_hours: 2,
      gap_after: [false, false],
      gap_reasons: [null, null],
      original_point_count: 2,
      downsampled: false,
    },
  ],
  quality_filter: ['good', 'suspect'],
  quality_exclusions: [],
  warnings: [],
};

function explicitLayout(results: RunAssayResult[], samples: SampleRead[]) {
  const groups = assaySeriesForSnapshot(results, samples).series;
  return {
    axes: [
      { id: 1 as const, unit: 'AU', variables: [runData.variables[0].series_id] },
      ...groups.map((group) => ({ id: 2 as const, unit: group.unit, variables: [group.key] })),
    ],
    hidden: [],
  };
}

describe('run time-series chart options', () => {
  it('pairs variable values with variable times instead of unified_time indexes', () => {
    const [series] = buildRunTimeSeriesSeries(runData, TEST_CHART_THEME, layoutFor(runData));

    expect(series.data).toEqual([
      [0, 0.1],
      [2, 0.8],
    ]);
  });

  it('breaks and shades a server-marked gap in the run overlay', () => {
    const withGap: RunDataResponse = {
      ...runData,
      unified_time: [0, 1, 7, 8],
      variables: [
        {
          ...runData.variables[0],
          times: [0, 1, 7, 8],
          values: [1, 2, 3, 4],
          median_interval_hours: 1,
          gap_after: [false, true, false, false],
        },
      ],
    };

    const [series] = buildRunTimeSeriesSeries(withGap, TEST_CHART_THEME, layoutFor(withGap));

    expect(series).toMatchObject({
      data: [
        [0, 1],
        [1, 2],
        [7, null],
        [7, 3],
        [8, 4],
      ],
      markArea: { data: [[{ xAxis: 1 }, { xAxis: 7 }]] },
    });
  });
});

describe('assay scatter overlay', () => {
  it('requires its own acquisition key and does not infer an overlay from a matching metric', () => {
    const overlay = { results: [makeAssay()], samples: [makeSample()] };
    expect(
      buildRunAssayScatterSeries(runData, TEST_CHART_THEME, layoutFor(runData), overlay)
    ).toEqual([]);
    const series = buildRunAssayScatterSeries(
      runData,
      TEST_CHART_THEME,
      explicitLayout(overlay.results, overlay.samples),
      overlay
    );
    expect(series).toHaveLength(1);
    expect(series[0]).toMatchObject({ type: 'scatter', yAxisIndex: 1, data: [[1, 0.5]] });
  });

  it('plots independent assays with no continuous counterpart and retains repeated times', () => {
    const overlay = {
      results: [
        makeAssay({ metric_code: 'other' }),
        makeAssay({
          id: 'second',
          metric_code: 'other',
          value_numeric: 2,
          canonical_value_numeric: 2,
        }),
      ],
      samples: [makeSample()],
    };
    const series = buildRunTimeSeriesSeries(
      runData,
      TEST_CHART_THEME,
      explicitLayout(overlay.results, overlay.samples),
      overlay
    );
    expect(series.map((entry) => entry.type)).toEqual(['line', 'scatter']);
    expect(series[1].data).toEqual([
      [1, 0.5],
      [1, 2],
    ]);
  });

  it('rings a suspect assay result outside a good one at the same time and value', () => {
    const overlay = {
      results: [makeAssay(), makeAssay({ id: 'second', quality: 'suspect' })],
      samples: [makeSample()],
    };
    const [good, suspect] = buildRunAssayScatterSeries(
      runData,
      TEST_CHART_THEME,
      explicitLayout(overlay.results, overlay.samples),
      overlay
    );

    expect(good.data).toEqual([[1, 0.5]]);
    expect(suspect.data).toEqual([[1, 0.5]]);
    expect(Number(suspect.symbolSize)).toBeGreaterThan(Number(good.symbolSize));
  });

  it('uses canonical values and leaves unconvertible results out', () => {
    const overlay = {
      results: [
        makeAssay({
          canonical_status: 'converted',
          value_numeric: 1000,
          canonical_value_numeric: 1,
        }),
        makeAssay({ canonical_status: 'unconvertible' }),
      ],
      samples: [makeSample()],
    };
    const series = buildRunAssayScatterSeries(
      runData,
      TEST_CHART_THEME,
      explicitLayout(overlay.results, overlay.samples),
      overlay
    );
    expect(series[0].data).toEqual([[1, 1]]);
    expect(
      assaySeriesForSnapshot(overlay.results, overlay.samples).excluded.map(({ reason }) => reason)
    ).toEqual(['unconvertible']);
  });

  it.each<[string, RunAssayResult, SampleRead]>([
    [
      'nonnumeric',
      makeAssay({
        canonical_status: 'no_value',
        value_numeric: null,
        canonical_value_numeric: null,
      }),
      makeSample(),
    ],
    ['untimed', makeAssay(), makeSample({ sample_time_hours: null })],
  ])('does not plot a %s assay', (_name, result, sample) => {
    const overlay = { results: [result], samples: [sample] };
    expect(
      buildRunAssayScatterSeries(
        runData,
        TEST_CHART_THEME,
        explicitLayout(overlay.results, overlay.samples),
        overlay
      )
    ).toEqual([]);
  });
});

describe('buildRunFlaggedScatterSeries', () => {
  function withQualities(qualities: ('good' | 'suspect' | 'bad')[]): RunDataResponse {
    return {
      ...runData,
      quality_filter: ['good', 'suspect', 'bad'],
      variables: [
        {
          ...runData.variables[0],
          times: [0, 1, 2],
          values: [0.1, 0.4, 0.8],
          qualities,
          gap_after: [false, false, false],
        },
      ],
    };
  }

  it('skips a variable the layout hides', () => {
    const data = withQualities(['good', 'suspect', 'bad']);
    expect(
      buildRunFlaggedScatterSeries(data, TEST_CHART_THEME, {
        axes: [],
        hidden: ['OD600'],
      })
    ).toEqual([]);
  });
});

describe('runTimeSeriesLogOmissions', () => {
  it('counts each axis on its own, and reports only the logarithmic ones', () => {
    const data: RunDataResponse = {
      ...fourUnitRun,
      variables: [
        fourUnitRun.variables[0],
        { ...fourUnitRun.variables[1], values: [7, 0, -1, 6.8] },
      ],
    };

    expect(
      runTimeSeriesLogOmissions(data, layoutFor(data), new Map<AxisId, YAxisScale>([[2, 'log']]))
    ).toEqual([{ axisId: 2, omitted: 2, drawn: 2 }]);
  });
});
