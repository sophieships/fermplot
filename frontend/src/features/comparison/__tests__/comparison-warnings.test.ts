import { describe, expect, it } from 'vitest';
import {
  comparisonRequestFixture,
  comparisonResponseFixture,
  runListItemFixture,
} from '@/__tests__/fixtures/run';
import type { RunComparisonResponse, RunComparisonWarning } from '@/lib/api/endpoints/runs';
import {
  comparisonWarningLabel,
  groupComparisonWarnings,
  withRunNames,
} from '../lib/comparison-warnings';

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const runBId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

function buildComparison(
  warnings: RunComparisonWarning[],
  maxPointsPerSeries = 1000
): RunComparisonResponse {
  return comparisonResponseFixture({
    eligibility_exclusions: [],
    request: comparisonRequestFixture({
      run_ids: [runAId, runBId],
      compatibility_mode: 'warn',
      max_points_per_series: maxPointsPerSeries,
    }),
    alignment: { mode: 'relative', x_field: 'times', sparse: true, interpolation: 'none' },
    runs: [
      runListItemFixture({ id: runAId, name: 'Run A' }),
      runListItemFixture({ id: runBId, name: 'Run B' }),
    ],
    metrics: [],
    series: [],
    missing_series: [],
    warnings,
  });
}

function downsampleWarning(runId: string, variableName: string): RunComparisonWarning {
  return {
    code: 'series_downsampled',
    message: `Series '${variableName}' for run '${runId}' was downsampled to 1000 points.`,
    detail: { run_id: runId, variable_name: variableName },
  };
}

describe('comparisonWarningLabel', () => {
  it('passes an unknown code through rather than rendering undefined', () => {
    expect(comparisonWarningLabel('some_future_code')).toBe('some_future_code');
  });
});

describe('groupComparisonWarnings', () => {
  it('collapses every downsample warning into one counted summary', () => {
    const warnings = [runAId, runBId].flatMap((runId) =>
      ['OD600', 'pH', 'agitation'].map((metric) => downsampleWarning(runId, metric))
    );

    const [group, ...rest] = groupComparisonWarnings(buildComparison(warnings));

    expect(rest).toEqual([]);
    expect(group.code).toBe('series_downsampled');
    expect(group.label).toBe('Series downsampled');
    expect(group.count).toBe(6);
    expect(group.summary).toBe('6 series downsampled to 1000 points');
    expect(group.details).toHaveLength(6);
  });

  it('reports the points actually kept when the backend sends the counts', () => {
    const warnings = [runAId, runBId].map((runId) => ({
      ...downsampleWarning(runId, 'OD600'),
      detail: {
        run_id: runId,
        variable_name: 'OD600',
        point_count: 1000,
        original_point_count: 24_500,
      },
    }));

    const [group] = groupComparisonWarnings(buildComparison(warnings));

    expect(group.summary).toBe('2 series downsampled, keeping 2,000 of 49,000 points');
  });

  it('reports the point budget the backend actually applied', () => {
    const warnings = [downsampleWarning(runAId, 'OD600'), downsampleWarning(runBId, 'OD600')];

    const [group] = groupComparisonWarnings(buildComparison(warnings, 250));

    expect(group.summary).toBe('2 series downsampled to 250 points');
  });

  it('keeps a lone warning as its own message with nothing to expand', () => {
    const warning: RunComparisonWarning = {
      code: 'missing_absolute_timestamps',
      message: 'Some returned points only have relative time_hours.',
      detail: { run_id: runBId, variable_name: 'OD600' },
    };

    const [group] = groupComparisonWarnings(buildComparison([warning]));

    expect(group.count).toBe(1);
    expect(group.summary).toBe('Some returned points only have relative time_hours.');
    expect(group.details).toEqual([]);
  });

  it('keeps each code in its own group, ordered by first appearance', () => {
    const warnings: RunComparisonWarning[] = [
      downsampleWarning(runAId, 'OD600'),
      {
        code: 'missing_absolute_timestamps',
        message: 'Run A has no absolute timestamps.',
        detail: { run_id: runAId, variable_name: 'OD600' },
      },
      downsampleWarning(runBId, 'OD600'),
      {
        code: 'missing_absolute_timestamps',
        message: 'Run B has no absolute timestamps.',
        detail: { run_id: runBId, variable_name: 'pH' },
      },
    ];

    const groups = groupComparisonWarnings(buildComparison(warnings));

    expect(groups.map((group) => group.code)).toEqual([
      'series_downsampled',
      'missing_absolute_timestamps',
    ]);
    expect(groups[1].summary).toBe('2 warnings across 2 metrics and 2 runs');
  });

  it('counts runs alone when a code carries no metric', () => {
    const warnings = [runAId, runBId].map(
      (runId): RunComparisonWarning => ({
        code: 'no_curated_measurements',
        message: `Run '${runId}' has no curated measurements.`,
        detail: { run_id: runId },
      })
    );

    const [group] = groupComparisonWarnings(buildComparison(warnings));

    expect(group.summary).toBe('2 warnings across 2 runs');
  });

  it('returns nothing when the comparison is clean', () => {
    expect(groupComparisonWarnings(buildComparison([]))).toEqual([]);
  });

  it('names runs in both the summary and the expanded details', () => {
    const runNames = new Map([
      [runAId, 'Batch 12'],
      [runBId, 'Batch 13'],
    ]);
    const warnings: RunComparisonWarning[] = [
      downsampleWarning(runAId, 'OD600'),
      downsampleWarning(runBId, 'OD600'),
      {
        code: 'missing_phase',
        message: `Run '${runAId}' has no phase 'production'.`,
        detail: { run_id: runAId, phase_filter: 'production' },
      },
    ];

    const [downsampled, missingPhase] = groupComparisonWarnings(
      buildComparison(warnings),
      runNames
    );

    expect(downsampled.details).toEqual([
      "Series 'OD600' for run 'Batch 12' was downsampled to 1000 points.",
      "Series 'OD600' for run 'Batch 13' was downsampled to 1000 points.",
    ]);
    expect(missingPhase.summary).toBe("Run 'Batch 12' has no phase 'production'.");
  });
});

describe('withRunNames', () => {
  it('substitutes every run id it holds a name for', () => {
    const runNames = new Map([[runAId, 'Batch 12']]);

    expect(withRunNames(`Run '${runAId}' and run '${runAId}' differ.`, runNames)).toBe(
      "Run 'Batch 12' and run 'Batch 12' differ."
    );
  });

  it('matches an id the backend upper-cased', () => {
    const runNames = new Map([[runAId, 'Batch 12']]);

    expect(withRunNames(`Run '${runAId.toUpperCase()}' is empty.`, runNames)).toBe(
      "Run 'Batch 12' is empty."
    );
  });

  it('shortens an id no chip can name rather than spilling 36 characters', () => {
    expect(withRunNames(`Run '${runBId}' is empty.`, new Map())).toBe(
      "Run 'bbbbbbbb\u2026' is empty."
    );
    expect(withRunNames(`Run '${runBId}' is empty.`)).toBe("Run 'bbbbbbbb\u2026' is empty.");
  });

  it('leaves text with no run id untouched', () => {
    expect(withRunNames('Some returned points only have relative time_hours.')).toBe(
      'Some returned points only have relative time_hours.'
    );
  });
});
