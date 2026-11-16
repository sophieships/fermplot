import { describe, expect, it } from 'vitest';
import {
  AnalysisRunListResponseSchema,
  AnalysisRunReadSchema,
} from '../analysis.schema';

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const analysisRunId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

const analysisRun = {
  id: analysisRunId,
  run_id: runId,
  analysis_type: 'growth_rate',
  method_version: 'growth_rate.v2',
  quality_filter: ['good', 'suspect'],
  warnings: [
    {
      code: 'sparse_data',
      message: 'growth_rate has too few points for a robust calculation.',
      detail: { points: 2 },
    },
  ],
  status: 'completed',
  created_at: '2026-08-10T09:00:00Z',
  created_by: 'scientist',
  results: [{ id: 'result-1', result_type: 'growth_rate' }],
};

describe('analysis run schemas', () => {
  it('parses a listed analysis run and drops its nested results tree', () => {
    const parsed = AnalysisRunListResponseSchema.parse({
      analysis_runs: [analysisRun],
      total: 1,
      limit: 50,
      offset: 0,
      has_more: false,
    });

    expect(parsed.analysis_runs[0].quality_filter).toEqual(['good', 'suspect']);
    expect(parsed.analysis_runs[0].warnings?.[0].message).toContain('too few points');
    expect(parsed.analysis_runs[0]).not.toHaveProperty('results');
  });

  it('rejects a warning without the message the tab renders', () => {
    const result = AnalysisRunReadSchema.safeParse({
      ...analysisRun,
      warnings: [{ code: 'sparse_data' }],
    });

    expect(result.success).toBe(false);
  });

  it('rejects a quality filter outside the good/suspect/bad vocabulary', () => {
    const result = AnalysisRunReadSchema.safeParse({ ...analysisRun, quality_filter: ['great'] });

    expect(result.success).toBe(false);
  });
});
