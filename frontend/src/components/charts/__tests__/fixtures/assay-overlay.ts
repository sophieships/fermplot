import { makeSample } from '@/__tests__/fixtures/run';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureAssayReadFields,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import type { Quality } from '@/lib/validation/common.schema';
import type { RunAssayOverlay } from '../../run-time-series-options';
import { fourUnitRun } from './synthetic-runs';

export function assayOverlay(points: readonly [number, number, Quality][]): RunAssayOverlay {
  return {
    samples: points.map(([hours], index) =>
      makeSample({
        id: `sample-${index}`,
        run_id: fourUnitRun.run_id,
        sample_code: `S-${index}`,
        sample_time_hours: hours,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      })
    ),
    results: points.map(([, value, quality], index) => ({
      ...fixtureAssayReadFields,
      acquisition_id: FIXTURE_ACQUISITION_ID,
      acquisition_source_segment_id: null,
      observation_origin: fixtureOrigin(),
      descriptor: fixtureDescriptor(fourUnitRun.run_id, { unit_symbol: 'pH' }),
      id: `result-${index}`,
      sample_id: `sample-${index}`,
      run_id: fourUnitRun.run_id,
      measurement_type_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
      metric_code: 'pH',
      metric_display_name: 'pH',
      unit_symbol: 'pH',
      value_numeric: value,
      canonical_status: 'converted' as const,
      canonical_value_numeric: value,
      quality,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    })),
  };
}
