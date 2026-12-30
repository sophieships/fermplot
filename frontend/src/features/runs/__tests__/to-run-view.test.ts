import { describe, expect, it } from 'vitest';
import type { RunSummary } from '@/lib/api/endpoints/runs';
import { fixtureRunSummaryFields } from '@/lib/validation/__tests__/series-fixtures';
import { toRunView } from '../runs-view';

const BASE_SUMMARY: RunSummary = {
  ...fixtureRunSummaryFields,
  id: 'run-1',
  name: 'BPR-2024-001',
  status: 'completed',
  data_revision: '0',
  timezone: 'UTC',
  run_start_ts_utc: '2024-01-15T08:00:00Z',
  run_end_ts_utc: '2024-01-22T20:30:00Z',
  created_at: '2024-01-14T10:00:00Z',
  experiment_id: 'exp-1',
};

describe('toRunView', () => {
  it('reads the start, end and creation times', () => {
    expect(toRunView(BASE_SUMMARY)).toMatchObject({
      startTime: new Date('2024-01-15T08:00:00Z'),
      endTime: new Date('2024-01-22T20:30:00Z'),
      createdAt: new Date('2024-01-14T10:00:00Z'),
    });
  });

  it('returns undefined for startTime/endTime when date string is invalid', () => {
    const invalidSummary = {
      ...BASE_SUMMARY,
      run_start_ts_utc: 'not-a-date',
      run_end_ts_utc: 'also-not-a-date',
    };
    const view = toRunView(invalidSummary);

    expect(view.startTime).toBeUndefined();
    expect(view.endTime).toBeUndefined();
  });
});
