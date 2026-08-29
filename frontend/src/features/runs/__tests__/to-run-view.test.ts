import { describe, expect, it } from 'vitest';
import { RunSummarySchema } from '@/lib/validation/runs.schema';
import { toRunView } from '../runs-view';
import { RunStatus } from '../types';

const BASE_SUMMARY = {
  id: 'run-1',
  name: 'BPR-2024-001',
  status: 'completed' as const,
  data_revision: '0',
  timezone: 'UTC',
  run_start_ts_utc: '2024-01-15T08:00:00Z',
  run_end_ts_utc: '2024-01-22T20:30:00Z',
  created_at: '2024-01-14T10:00:00Z',
  experiment_id: 'exp-1',
};

describe('toRunView', () => {
  it('maps valid summary to RunView', () => {
    const summary = RunSummarySchema.parse(BASE_SUMMARY);
    const view = toRunView(summary);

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
    const summary = RunSummarySchema.parse({
      ...BASE_SUMMARY,
      timezone: null,
      run_start_ts_utc: null,
      run_end_ts_utc: null,
      experiment_id: null,
    });
    const view = toRunView(summary);

    expect(view.timezone).toBeUndefined();
    expect(view.startTime).toBeUndefined();
    expect(view.endTime).toBeUndefined();
    expect(view.experimentId).toBeUndefined();
  });

  it('returns undefined for startTime/endTime when date string is invalid', () => {
    // Parse with a valid status, then override dates at the mapping layer
    const summary = RunSummarySchema.parse(BASE_SUMMARY);
    const invalidSummary = {
      ...summary,
      run_start_ts_utc: 'not-a-date',
      run_end_ts_utc: 'also-not-a-date',
    };
    const view = toRunView(invalidSummary);

    expect(view.startTime).toBeUndefined();
    expect(view.endTime).toBeUndefined();
  });

  it('returns undefined for createdAt when date string is invalid', () => {
    const summary = RunSummarySchema.parse(BASE_SUMMARY);
    const view = toRunView({ ...summary, created_at: 'not-a-date' });

    expect(view.createdAt).toBeUndefined();
  });

  it('rejects invalid status values at schema level', () => {
    expect(() => RunSummarySchema.parse({ ...BASE_SUMMARY, status: 'invalid-status' })).toThrow();
  });

  it('accepts all valid RunStatus values', () => {
    for (const status of Object.values(RunStatus)) {
      const summary = RunSummarySchema.parse({ ...BASE_SUMMARY, status });
      const view = toRunView(summary);
      expect(view.status).toBe(status);
    }
  });
});
