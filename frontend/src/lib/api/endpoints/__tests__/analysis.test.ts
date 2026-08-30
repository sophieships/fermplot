// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ValidationError } from '../../errors';
import { analysisAPI } from '../analysis';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3100',
  },
  writable: true,
});

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const analysisRunId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const metricId = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

const analysisRunResponse = {
  id: analysisRunId,
  run_id: runId,
  analysis_type: 'growth_rate',
  method_version: 'growth_rate.v2',
  quality_filter: ['good', 'suspect'],
  warnings: [{ code: 'sparse_data', message: 'Too few points.', detail: { points: 2 } }],
  status: 'completed',
  created_at: '2026-08-10T09:00:00Z',
  created_by: 'scientist',
  results: [],
};

const derivedMetricResponse = {
  id: metricId,
  run_id: runId,
  result_type: 'growth_rate',
  variable_code: 'od_600',
  variable_display_name: 'OD 600',
  method_version: 'growth_rate.v2',
  version: 1,
  lineage_hash: 'abc',
  current_lineage_hash: 'abc',
  stale: false,
  value_numeric: 0.42,
  value_json: { scalar_outputs: { growth_rate: 0.42 } },
  computed_quality_filter: ['good', 'suspect'],
  created_at: '2026-08-10T09:00:00Z',
};

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('analysis API client', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('validates and posts a run-scoped analysis run', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(analysisRunResponse));

    const created = await analysisAPI.create({ run_id: runId, quality: 'good,suspect' });

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/analysis-runs',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ run_id: runId, quality: 'good,suspect' }),
      })
    );
    expect(created.status).toBe('completed');
    expect(created.quality_filter).toEqual(['good', 'suspect']);
  });

  it('rejects a create request without a run id before sending', () => {
    expect(() => analysisAPI.create({ run_id: '' })).toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('filters the analysis-run list by run', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        analysis_runs: [analysisRunResponse],
        total: 1,
        limit: 50,
        offset: 0,
        has_more: false,
      })
    );

    const listed = await analysisAPI.list({ run_id: runId, limit: 50 });

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/analysis-runs?run_id=${runId}&limit=50`,
      expect.any(Object)
    );
    expect(listed.analysis_runs[0].id).toBe(analysisRunId);
  });

  it('gets one analysis run', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(analysisRunResponse));

    const fetched = await analysisAPI.get(analysisRunId);

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/analysis-runs/${analysisRunId}`,
      expect.any(Object)
    );
    expect(fetched.analysis_type).toBe('growth_rate');
  });

  it('reads derived metrics for a run under a quality filter', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        run_id: runId,
        requested_quality_filter: ['good'],
        current_lineage_hash: 'abc',
        metrics: [derivedMetricResponse],
        total: 1,
      })
    );

    const metrics = await analysisAPI.derivedMetrics(runId, { quality: 'good' });

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/runs/${runId}/derived-metrics?quality=good`,
      expect.any(Object)
    );
    expect(metrics.requested_quality_filter).toEqual(['good']);
    expect(metrics.metrics[0].version).toBe(1);
  });

  it('attempts each write exactly once', async () => {
    // The client retries 5xx up to three attempts by default, regardless of method. Every
    // attempt at these two writes appends rows, so one click must mean one request.
    mockFetch.mockResolvedValue(
      new Response(JSON.stringify({ detail: 'boom' }), {
        status: 500,
        statusText: 'Server Error',
        headers: { 'Content-Type': 'application/json' },
      })
    );

    await expect(analysisAPI.recompute(runId, { quality: 'good' })).rejects.toThrow();
    expect(mockFetch).toHaveBeenCalledTimes(1);

    mockFetch.mockClear();
    await expect(analysisAPI.create({ run_id: runId })).rejects.toThrow();
    expect(mockFetch).toHaveBeenCalledTimes(1);

    // And a caller cannot widen it: the guard is applied after the caller's config, the way
    // `schema` already was.
    mockFetch.mockClear();
    await expect(
      analysisAPI.recompute(runId, { quality: 'good' }, { retry: { times: 3, delay: 1 } })
    ).rejects.toThrow();
    expect(mockFetch).toHaveBeenCalledTimes(1);
  });

  it('posts a recompute with its quality filter', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        analysis_run: analysisRunResponse,
        requested_quality_filter: ['good', 'suspect'],
        current_lineage_hash: 'abc',
        metrics: [derivedMetricResponse],
      })
    );

    const recomputed = await analysisAPI.recompute(runId, { quality: 'good,suspect' });

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/runs/${runId}/derived-metrics/recompute`,
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ quality: 'good,suspect' }),
      })
    );
    expect(recomputed.metrics).toHaveLength(1);
    expect(recomputed.analysis_run.id).toBe(analysisRunId);
  });
});
