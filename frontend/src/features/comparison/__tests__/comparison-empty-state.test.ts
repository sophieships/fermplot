import {
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { describe, expect, it } from 'vitest';
import type { RunComparisonResponse, RunComparisonWarning } from '@/lib/validation/runs.schema';
import {
  COMPARISON_WARNING_LABELS,
  comparisonEmptyState,
  comparisonWarningLabel,
} from '../lib/comparison-empty-state';

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const runBId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

function buildComparison(overrides: Partial<RunComparisonResponse> = {}): RunComparisonResponse {
  return {
    eligibility_exclusions: [],
    request: { run_ids: [runAId, runBId], compatibility_mode: 'warn' },
    alignment: { mode: 'relative', x_field: 'time_hours', sparse: true, interpolation: 'none' },
    runs: [
      { id: runAId, name: 'Run A', status: 'completed', created_at: '2026-01-01T00:00:00Z' },
      { id: runBId, name: 'Run B', status: 'completed', created_at: '2026-01-01T00:00:00Z' },
    ],
    metrics: [],
    series: [],
    missing_series: [],
    warnings: [],
    ...overrides,
  } as unknown as RunComparisonResponse;
}

function warning(code: string, detail: Record<string, unknown>): RunComparisonWarning {
  return { code, message: `${code} happened`, detail } as unknown as RunComparisonWarning;
}

describe('comparisonEmptyState', () => {
  it('returns null when there is something to plot', () => {
    const comparison = buildComparison({
      metrics: [
        { variable_name: 'od_600', variable_display_name: 'OD 600', units: [], run_ids: [runAId] },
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
          points: [
            {
              observation_origin: fixtureOrigin(),
              time_hours: 0,
              ts_utc: null,
              value: 1,
              quality: 'good',
            },
          ],
          point_count: 1,
          downsampled: false,
        },
      ],
    } as unknown as Partial<RunComparisonResponse>);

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
    expect(state?.causes[0].hint).toContain('Clear the phase filter in Context');
  });

  it('explains that no alignment can place a point with no timestamp', () => {
    const comparison = buildComparison({
      alignment: {
        mode: 'absolute',
        x_field: 'ts_utc',
        sparse: true,
        interpolation: 'none',
      },
      warnings: [warning('missing_absolute_timestamps', { run_id: runAId })],
    } as unknown as Partial<RunComparisonResponse>);

    const state = comparisonEmptyState(comparison);

    expect(state?.kind).toBe('filtered');
    expect(state?.causes[0].hint).toContain('no absolute timestamp');
    expect(state?.causes[0].hint).toContain('Declaring an origin');
  });

  it('offers no anchor hint on an absolute read, where the anchor drops nothing', () => {
    const comparison = buildComparison({
      alignment: { mode: 'absolute', x_field: 'ts_utc', sparse: true, interpolation: 'none' },
      warnings: [warning('missing_anchor', { run_id: runAId, event_anchor: 'inoculation' })],
    } as unknown as Partial<RunComparisonResponse>);

    const state = comparisonEmptyState(comparison);

    const relative = comparisonEmptyState(buildComparison({ warnings: comparison.warnings }));

    expect(state?.causes[0].hint).toBeNull();
    expect(relative?.causes[0].hint).toContain('Clear the event anchor');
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

describe('comparisonWarningLabel', () => {
  it('humanizes every code the schema allows', () => {
    for (const [code, label] of Object.entries(COMPARISON_WARNING_LABELS)) {
      expect(comparisonWarningLabel(code)).toBe(label);
      expect(label).not.toContain('_');
    }
  });

  it('passes an unknown code through rather than rendering undefined', () => {
    expect(comparisonWarningLabel('some_future_code')).toBe('some_future_code');
  });
});
