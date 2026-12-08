import { describe, expect, it } from 'vitest';
import {
  comparisonRequestFixture,
  comparisonResponseFixture,
  runListItemFixture,
} from '@/__tests__/fixtures/run';
import type { RunComparisonResponse, RunComparisonWarning } from '@/lib/api/endpoints/runs';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { comparisonEmptyState } from '../lib/comparison-empty-state';

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const runBId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

function buildComparison(overrides: Partial<RunComparisonResponse> = {}): RunComparisonResponse {
  return comparisonResponseFixture({
    eligibility_exclusions: [],
    request: comparisonRequestFixture({ run_ids: [runAId, runBId] }),
    alignment: { mode: 'relative', x_field: 'times', sparse: true, interpolation: 'none' },
    runs: [
      runListItemFixture({ id: runAId, name: 'Run A' }),
      runListItemFixture({ id: runBId, name: 'Run B' }),
    ],
    metrics: [],
    series: [],
    missing_series: [],
    warnings: [],
    ...overrides,
  });
}

function warning(
  code: RunComparisonWarning['code'],
  detail: Record<string, unknown>
): RunComparisonWarning {
  return { code, message: `${code} happened`, detail };
}

describe('comparisonEmptyState', () => {
  it('returns null when there is something to plot', () => {
    const comparison = buildComparison({
      metrics: [
        {
          variable_name: 'od_600',
          variable_display_name: 'OD 600',
          units: [],
          run_ids: [runAId],
          measurement_category: null,
        },
      ],
      series: [
        {
          acquisition_id: FIXTURE_ACQUISITION_ID,
          descriptor: fixtureDescriptor(runAId, { unit_symbol: null }),
          series_id: 'od_600',
          run_id: runAId,
          variable_name: 'od_600',
          variable_display_name: 'OD 600',
          unit: null,
          observation_origins: [fixtureOrigin()],
          times: [0],
          source_time_hours: [0],
          timestamps: [null],
          values: [1],
          qualities: ['good'],
          summary: { last: 1, min: 1, max: 1, mean: 1, last_tie_count: 1 },
          downsampled: false,
          original_point_count: 1,
          median_interval_hours: null,
          gap_after: [false],
          frame: 'run_relative',
          anchor_event_type: null,
        },
      ],
    });

    expect(comparisonEmptyState(comparison)).toBeNull();
  });

  it('says the runs were never ingested when every run reports no curated data', () => {
    const comparison = buildComparison({
      warnings: [
        warning('no_curated_measurements', { run_id: runAId, unresolved_mapping_count: 17 }),
        warning('no_curated_measurements', { run_id: runBId, unresolved_mapping_count: 17 }),
      ],
    });

    const state = comparisonEmptyState(
      comparison,
      new Map([
        [runAId, 'Run A'],
        [runBId, 'Run B'],
      ])
    );

    expect(state?.kind).toBe('no-data');
    expect(state?.title).toBe('These runs have no measurements yet');
    expect(state?.causes.map((cause) => cause.runName)).toEqual(['Run A', 'Run B']);
  });

  it('names the filter that dropped every point', () => {
    const comparison = buildComparison({
      warnings: [warning('missing_phase', { run_id: runAId, phase_filter: 'production' })],
    });

    const state = comparisonEmptyState(comparison, new Map([[runAId, 'Run A']]));

    expect(state?.kind).toBe('filtered');
    expect(state?.causes[0].label).toBe('Phase not found');
    expect(state?.causes[0].hint).toBe('Define that phase on these runs.');
    expect(state?.offerElapsed).toBe(false);
  });

  it('offers elapsed time when the event anchor dropped every point', () => {
    const state = comparisonEmptyState(
      buildComparison({
        request: comparisonRequestFixture({
          run_ids: [runAId, runBId],
          event_anchor_kind: 'inoculation',
        }),
        warnings: [
          warning('missing_anchor', { run_id: runAId, event_anchor: 'inoculation' }),
          warning('missing_anchor', { run_id: runBId, event_anchor: 'inoculation' }),
        ],
      })
    );

    expect(state?.kind).toBe('filtered');
    expect(state?.offerElapsed).toBe(true);
    expect(state?.causes.map((cause) => cause.hint)).toEqual([
      'Switch the alignment to Elapsed time.',
      'Switch the alignment to Elapsed time.',
    ]);
  });

  it('explains that no alignment can place a point with no timestamp', () => {
    const comparison = buildComparison({
      alignment: {
        mode: 'absolute',
        x_field: 'timestamps',
        sparse: true,
        interpolation: 'none',
      },
      warnings: [warning('missing_absolute_timestamps', { run_id: runAId })],
    });

    const state = comparisonEmptyState(comparison);

    expect(state?.kind).toBe('filtered');
    expect(state?.causes[0].hint).toContain('no absolute timestamp');
    expect(state?.causes[0].hint).toContain('Declaring an origin');
    expect(state?.offerElapsed).toBe(true);
  });

  it('offers no anchor hint on an absolute read, where the anchor drops nothing', () => {
    const comparison = buildComparison({
      alignment: { mode: 'absolute', x_field: 'timestamps', sparse: true, interpolation: 'none' },
      warnings: [warning('missing_anchor', { run_id: runAId, event_anchor: 'inoculation' })],
    });

    const state = comparisonEmptyState(comparison);

    const relative = comparisonEmptyState(buildComparison({ warnings: comparison.warnings }));

    expect(state?.causes[0].hint).toBeNull();
    expect(state?.offerElapsed).toBe(false);
    expect(relative?.causes[0].hint).toBe('Switch the alignment to Elapsed time.');
  });

  it('prefers the filter explanation when both kinds of warning are present', () => {
    const comparison = buildComparison({
      warnings: [
        warning('no_curated_measurements', { run_id: runAId, unresolved_mapping_count: 3 }),
        warning('missing_anchor', { run_id: runBId, event_anchor: 'inoculation' }),
      ],
    });

    expect(comparisonEmptyState(comparison)?.kind).toBe('filtered');
  });

  // The comparison UI has no quality control, so the copy must not send the reader
  // looking for one.
  it('says what comparison plots rather than naming a filter the UI has not got', () => {
    const state = comparisonEmptyState(
      buildComparison({
        metrics: [
          {
            variable_name: 'od_600',
            variable_display_name: 'OD 600',
            units: [],
            run_ids: [runAId],
          },
        ],
      } as unknown as Partial<RunComparisonResponse>)
    );

    expect(state?.kind).toBe('no-match');
    expect(state?.description).toContain('curation marked invalid are never plotted');
    expect(state?.description).not.toContain('quality filter');
  });

  it('falls back to a neutral explanation with no warnings at all', () => {
    const state = comparisonEmptyState(buildComparison());

    expect(state?.kind).toBe('no-match');
    expect(state?.description).toContain('returned no numeric metrics');
    expect(state?.causes).toEqual([]);
  });
});
