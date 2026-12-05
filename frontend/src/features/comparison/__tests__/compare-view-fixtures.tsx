import { QueryClientProvider } from '@tanstack/react-query';
import type { ReactElement, ReactNode } from 'react';
import { comparisonRequestFixture, runListItemFixture } from '@/__tests__/fixtures/run';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { ThemeProvider } from '@/components/theme-provider';
import type {
  RunComparisonResponse,
  RunComparisonSeries,
  RunListItem,
} from '@/lib/api/endpoints/runs';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';

export const RUN_A = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
export const RUN_B = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

export function runSummary(id: string, name: string): RunListItem {
  return runListItemFixture({
    id,
    name,
    status: 'completed',
    created_at: '2026-08-18T00:00:00Z',
    run_start_ts_utc: '2026-08-18T00:00:00Z',
    duration_hours: 48,
    program: 'FP-MAB-411',
    site: 'Singapore MSAT',
  });
}

export function series(
  runId: string,
  overrides: Partial<RunComparisonSeries> = {}
): RunComparisonSeries {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(runId, { unit_symbol: 'g/L' }),
    series_id: 'product_concentration',
    run_id: runId,
    variable_name: 'product_concentration',
    variable_display_name: 'Product Concentration (g/L)',
    unit: 'g/L',
    observation_origins: [fixtureOrigin(), fixtureOrigin()],
    times: [0, 24],
    source_time_hours: [0, 24],
    timestamps: ['2026-08-18T00:00:00Z', '2026-08-19T00:00:00Z'],
    values: [1, 4],
    qualities: ['good', 'good'],
    original_point_count: 2,
    downsampled: false,
    median_interval_hours: 24,
    gap_after: [false, false],
    frame: 'run_relative',
    anchor_event_type: null,
    ...overrides,
  };
}

export function comparison(
  entries: RunComparisonSeries[],
  runIds: string[] = [RUN_A, RUN_B]
): RunComparisonResponse {
  return {
    eligibility_exclusions: [],
    series_representation: 'acquisition-v1' as const,
    input_revisions: runIds.map((runId) => ({ run_id: runId, data_revision: '0' })),
    catalog_fingerprint: 'a'.repeat(64),
    fingerprint: 'b'.repeat(64),
    request: comparisonRequestFixture({
      run_ids: runIds,
      alignment: 'relative',
      max_points_per_series: 2000,
    }),
    events: {},
    event_alignment: null,
    quality_filter: ['good', 'suspect'],
    alignment: { mode: 'relative', x_field: 'times', sparse: true, interpolation: 'none' },
    runs: runIds.map((id) => runSummary(id, `run_${id[0]}`)),
    metrics: [
      {
        variable_name: 'product_concentration',
        variable_display_name: 'Product Concentration (g/L)',
        units: ['g/L'],
        measurement_category: 'process_variable',
        run_ids: runIds,
      },
    ],
    series: entries,
    missing_series: [],
    quality_exclusions: [],
    warnings: [],
  };
}

export function renderView(ui: ReactElement, search = `runs=${RUN_A},${RUN_B}`) {
  const client = createTestQueryClient();
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={client}>
        <ThemeProvider defaultTheme="light">{children}</ThemeProvider>
      </QueryClientProvider>
    );
  }
  return renderAt(search ? `/analytics/compare?${search}` : '/analytics/compare', ui, {
    wrapper: Wrapper,
  });
}
