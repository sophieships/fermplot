import { describe, expect, it } from 'vitest';
import type { RunSummary } from '@/lib/api/endpoints/runs';
import { RunStatus } from '@/lib/run-status';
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
  it('maps valid summary to RunView', () => {
    const view = toRunView(BASE_SUMMARY);

    expect(view.id).toBe('run-1');
    expect(view.name).toBe('BPR-2024-001');
    expect(view.status).toBe(RunStatus.COMPLETED);
    expect(view.timezone).toBe('UTC');
    expect(view.startTime).toEqual(new Date('2024-01-15T08:00:00Z'));
    expect(view.endTime).toEqual(new Date('2024-01-22T20:30:00Z'));
    expect(view.createdAt).toEqual(new Date('2024-01-14T10:00:00Z'));
    expect(view.experimentId).toBe('exp-1');
  });

  it('maps nullish optional fields to undefined', () => {
    const view = toRunView({
      ...BASE_SUMMARY,
      timezone: null,
      run_start_ts_utc: null,
      run_end_ts_utc: null,
      experiment_id: null,
    });

    expect(view.timezone).toBeUndefined();
    expect(view.startTime).toBeUndefined();
    expect(view.endTime).toBeUndefined();
    expect(view.experimentId).toBeUndefined();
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

  it('returns undefined for createdAt when date string is invalid', () => {
    const view = toRunView({ ...BASE_SUMMARY, created_at: 'not-a-date' });

    expect(view.createdAt).toBeUndefined();
  });
});
