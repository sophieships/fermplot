// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { ValidationError } from '../../errors';
import { type AnalysisRunListItem, analysisAPI } from '../analysis';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3100',
  },
  writable: true,
});

const runId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const analysisRunId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

const analysisRunResponse: AnalysisRunListItem = {
  id: analysisRunId,
  run_id: runId,
  analysis_type: 'growth_rate',
  method_version: 'growth_rate.v2',
  input_query: null,
  parameters: null,
  study_response: null,
  older_execution_count: 0,
  quality_filter: ['good', 'suspect'],
  warnings: [{ code: 'sparse_data', message: 'Too few points.', detail: { points: 2 } }],
  status: 'completed',
  created_at: '2026-08-10T09:00:00Z',
  created_by: 'scientist',
  results: [],
};

describe('analysis API client', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('reads the analysis-run list filtered by run', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        analysis_runs: [analysisRunResponse],
        total: 1,
        limit: 50,
        offset: 0,
        has_more: false,
      })
    );

    await expect(analysisAPI.list({ run_id: runId, limit: 50 })).resolves.toMatchObject({
      analysis_runs: [{ id: analysisRunId }],
    });

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/analysis-runs?run_id=${runId}&limit=50`,
      expect.any(Object)
    );
  });

  it('names the run and warning when the second run lacks warning display text', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        analysis_runs: [
          analysisRunResponse,
          {
            ...analysisRunResponse,
            id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
            warnings: [{ code: 'sparse_data' }],
          },
        ],
        total: 2,
        limit: 50,
        offset: 0,
        has_more: false,
      })
    );

    const result = analysisAPI.list();
    await expect(result).rejects.toBeInstanceOf(ValidationError);
    await expect(result).rejects.toMatchObject({
      message: 'Response validation failed',
      errors: { issues: [{ path: ['analysis_runs', 1, 'warnings', 0, 'message'] }] },
    });
  });
});
