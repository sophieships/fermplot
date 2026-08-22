import { describe, expect, it } from 'vitest';
import {
  AnalysisRunCreateSchema,
  AnalysisRunListResponseSchema,
  AnalysisRunReadSchema,
  DerivedMetricListResponseSchema,
  DerivedMetricRecomputeResponseSchema,
} from '../analysis.schema';

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const analysisRunId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const metricId = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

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

const derivedMetric = {
  id: metricId,
  run_id: runId,
  analysis_run_id: analysisRunId,
  result_type: 'growth_rate',
  variable_code: 'od_600',
  variable_display_name: 'OD 600',
  method_version: 'growth_rate.v2',
  version: 2,
  lineage_hash: 'abc',
  current_lineage_hash: 'def',
  stale: true,
  value_numeric: 0.42,
  value_json: { scalar_outputs: { growth_rate: 0.42 } },
  quality_filter: ['good', 'suspect'],
  computed_quality_filter: ['good', 'suspect'],
  created_at: '2026-08-10T09:00:00Z',
  created_by: 'scientist',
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

  it('requires a run id on a create request', () => {
    expect(AnalysisRunCreateSchema.parse({ run_id: runId, quality: 'good,suspect' })).toEqual({
      run_id: runId,
      quality: 'good,suspect',
    });
    expect(AnalysisRunCreateSchema.safeParse({ quality: 'good' }).success).toBe(false);
    expect(AnalysisRunCreateSchema.safeParse({ run_id: 'not-a-uuid' }).success).toBe(false);
  });
});

describe('derived metric schemas', () => {
  it('parses a derived-metric list with its requested filter', () => {
    const parsed = DerivedMetricListResponseSchema.parse({
      run_id: runId,
      requested_quality_filter: ['good'],
      current_lineage_hash: 'def',
      metrics: [derivedMetric],
      total: 1,
    });

    expect(parsed.requested_quality_filter).toEqual(['good']);
    expect(parsed.metrics[0].stale).toBe(true);
    expect(parsed.metrics[0].version).toBe(2);
  });

  it('keeps the unit and the row warnings, and passes the rest of value_json through', () => {
    const parsed = DerivedMetricListResponseSchema.parse({
      run_id: runId,
      requested_quality_filter: ['good'],
      metrics: [
        {
          ...derivedMetric,
          unit: '1/h',
          value_json: {
            scalar_outputs: { growth_rate: 0.42 },
            warnings: [{ code: 'sparse_data', message: 'Too few points.', detail: {} }],
          },
        },
      ],
      total: 1,
    });

    expect(parsed.metrics[0].unit).toBe('1/h');
    expect(parsed.metrics[0].value_json?.warnings?.[0].message).toBe('Too few points.');
    // The shaped `warnings` key must not cost the tab the rest of the payload.
    expect(parsed.metrics[0].value_json?.scalar_outputs).toEqual({ growth_rate: 0.42 });
  });

  it('rejects an empty unit rather than rendering a value with a blank label', () => {
    const result = DerivedMetricListResponseSchema.safeParse({
      run_id: runId,
      requested_quality_filter: ['good'],
      metrics: [{ ...derivedMetric, unit: '' }],
      total: 1,
    });

    expect(result.success).toBe(false);
  });

  it('rejects a row warning without the message the tab renders', () => {
    // Deliberately loud: one malformed diagnostic fails the read instead of vanishing.
    const result = DerivedMetricListResponseSchema.safeParse({
      run_id: runId,
      requested_quality_filter: ['good'],
      metrics: [{ ...derivedMetric, value_json: { warnings: [{ code: 'sparse_data' }] } }],
      total: 1,
    });

    expect(result.success).toBe(false);
  });

  it('accepts a series-only metric whose value is null', () => {
    const parsed = DerivedMetricListResponseSchema.parse({
      run_id: runId,
      requested_quality_filter: ['good', 'suspect'],
      metrics: [
        {
          ...derivedMetric,
          result_type: 'peaks',
          value_numeric: null,
          value_json: { series_outputs: { peak_times: [1, 2] } },
        },
      ],
      total: 1,
    });

    expect(parsed.metrics[0].value_numeric).toBeNull();
    expect(parsed.metrics[0].value_json).toEqual({ series_outputs: { peak_times: [1, 2] } });
  });

  it('rejects an empty requested quality filter', () => {
    const result = DerivedMetricListResponseSchema.safeParse({
      run_id: runId,
      requested_quality_filter: [],
      metrics: [],
      total: 0,
    });

    expect(result.success).toBe(false);
  });

  it('parses a recompute response with its analysis run', () => {
    const parsed = DerivedMetricRecomputeResponseSchema.parse({
      analysis_run: analysisRun,
      requested_quality_filter: ['good', 'suspect'],
      current_lineage_hash: 'def',
      metrics: [derivedMetric],
    });

    expect(parsed.analysis_run.status).toBe('completed');
    expect(parsed.metrics).toHaveLength(1);
  });
});
