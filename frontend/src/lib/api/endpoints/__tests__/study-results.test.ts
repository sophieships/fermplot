import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse as json } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import { run, study, summary } from '@/features/experiments/__tests__/study-results-fixtures';
import { experimentResponsesAPI } from '../experiment-responses';
import { studyResultsAPI } from '../study-results';

const id = 'aaaaaaaa-1111-4222-8333-444444444444';
const other = 'bbbbbbbb-1111-4222-8333-444444444444';
const jobId = 'cccccccc-1111-4222-8333-444444444444';
const mockFetch = vi.fn();

beforeEach(() => {
  vi.stubGlobal('fetch', mockFetch);
  mockFetch.mockReset();
});

describe('prepared study reads', () => {
  it('reads the matrix with a repeated selection', async () => {
    mockFetch.mockResolvedValue(json(study()));
    await studyResultsAPI.matrix(id, {
      response_ids: [id, other],
      reference_run_ids: [other],
      limit: 200,
      offset: 50,
      sort_response_id: id,
      direction: 'desc',
    });
    expect(requestUrl(mockFetch.mock.lastCall![0])).toMatchObject({
      path: `/api/experiments/${id}/matrix`,
      params: {
        response_ids: [id, other],
        reference_run_ids: other,
        limit: '200',
        offset: '50',
        sort_response_id: id,
        direction: 'desc',
      },
    });
  });

  it('uses one JSON parameter per typed selector for both matrix and export', async () => {
    const params = {
      limit: 50,
      offset: 0,
      condition_kind: 'planned' as const,
      factor_version_ids: JSON.stringify([id, other]),
      sort: JSON.stringify({ kind: 'factor', factor_version_id: id, direction: 'asc' }),
      value_filter: JSON.stringify({
        kind: 'factor',
        factor_version_id: id,
        operator: 'gte',
        value: '2.50',
      }),
      group_by: 'treatment' as const,
    };
    mockFetch.mockResolvedValue(json(study()));
    await studyResultsAPI.matrix(id, params);
    const matrixRequest = requestUrl(mockFetch.mock.lastCall![0]).params;
    expect(matrixRequest.factor_version_ids).toBe(JSON.stringify([id, other]));
    expect(matrixRequest.value_filter).toBe(params.value_filter);
    mockFetch.mockResolvedValue(new Response('matrix'));
    await studyResultsAPI.exportMatrix(id, { ...params, format: 'json' });
    expect(requestUrl(mockFetch.mock.lastCall![0]).params).toEqual({
      ...matrixRequest,
      format: 'json',
      representation: 'matrix',
    });
  });

  it('normalizes historical replicate names in the matrix', async () => {
    const biological = run();
    const technical = run();
    if (!biological.unit || !technical.unit) throw new Error('The rows need planned units.');
    biological.unit.replicate_kind = 'biological';
    technical.unit.replicate_kind = 'technical';
    mockFetch.mockResolvedValue(json(study({ rows: [biological, technical] })));

    const matrix = await studyResultsAPI.matrix(id, { limit: 50, offset: 0 });

    expect(matrix.rows.map((row) => row.unit?.replicate_kind)).toEqual(['independent', 'grouped']);
  });

  it('sends the factor and its condition source together on the summary', async () => {
    mockFetch.mockResolvedValue(json(summary()));
    const result = await studyResultsAPI.summary(id, {
      limit: 50,
      offset: 0,
      factor_id: other,
      condition_kind: 'recorded',
    });
    expect(result.options).not.toHaveProperty('second_factor_id');
    expect(result.responses[0]).not.toHaveProperty('plot');
    expect(requestUrl(mockFetch.mock.lastCall![0])).toMatchObject({
      path: `/api/experiments/${id}/summary`,
      params: { limit: '50', offset: '0', factor_id: other, condition_kind: 'recorded' },
    });
  });

  it('exports the matrix representation with the current matrix selection', async () => {
    mockFetch.mockResolvedValue(
      new Response('run,value\n', {
        headers: { 'Content-Disposition': 'attachment; filename=matrix.csv' },
      })
    );
    const download = await studyResultsAPI.exportMatrix(id, {
      response_ids: [id],
      reference_run_ids: [other],
      limit: 50,
      offset: 0,
      sort_response_id: id,
      direction: 'asc',
      format: 'csv',
    });
    expect(download.filename).toBe('matrix.csv');
    expect(await download.blob.text()).toBe('run,value\n');
    expect(requestUrl(mockFetch.mock.lastCall![0])).toMatchObject({
      path: `/api/experiments/${id}/export`,
      params: {
        response_ids: id,
        reference_run_ids: other,
        limit: '50',
        offset: '0',
        sort_response_id: id,
        direction: 'asc',
        format: 'csv',
        representation: 'matrix',
      },
    });
  });

  it('exports one completion milestone instead of any live matrix page', async () => {
    mockFetch.mockResolvedValue(new Response('run,value\n', { status: 200 }));
    await studyResultsAPI.exportMatrix(id, { completion_snapshot_id: other, format: 'json' });
    expect(requestUrl(mockFetch.mock.lastCall![0])).toEqual({
      path: `/api/experiments/${id}/export`,
      params: { completion_snapshot_id: other, format: 'json', representation: 'matrix' },
    });
  });
});

describe('response job commands', () => {
  it('cancels at the job control ETag with an idempotency key', async () => {
    mockFetch.mockResolvedValue(json({}));
    await experimentResponsesAPI
      .cancelJob(jobId, 'ui-key', `"response_job:${jobId}:4"`)
      .catch(() => undefined);
    const [url, config] = mockFetch.mock.calls[0];
    expect(requestUrl(url).path).toBe(`/api/response-jobs/${jobId}/cancel`);
    expect(new Headers(config.headers).get('If-Match')).toBe(`"response_job:${jobId}:4"`);
    expect(new Headers(config.headers).get('Idempotency-Key')).toBe('ui-key');
  });

  it('refuses a job ETag that is not a job control revision', async () => {
    mockFetch.mockResolvedValue(
      json({
        id: jobId,
        experiment_id: id,
        batch_id: other,
        run_id: other,
        response_id: other,
        spec_version_id: other,
        state: 'queued',
        failure_code: null,
        failure_detail: null,
        attempt_count: 0,
        control_revision: '4',
        etag: `"experiment:${id}:4"`,
        cancel_requested_at: null,
        created_at: '2026-09-05T00:00:00Z',
        finished_at: null,
        result: null,
      })
    );
    await expect(experimentResponsesAPI.job(jobId)).rejects.toThrow();
  });

  it('filters the job list by state and pages it', async () => {
    mockFetch.mockResolvedValue(json({}));
    await experimentResponsesAPI
      .jobs(id, { offset: 50, limit: 50, state: 'running' })
      .catch(() => undefined);
    expect(requestUrl(mockFetch.mock.lastCall![0])).toMatchObject({
      path: `/api/experiments/${id}/response-jobs`,
      params: { offset: '50', limit: '50', state: 'running' },
    });
  });
});

describe('response refresh and history boundary', () => {
  it('posts a bounded refresh with current experiment authority and no caller-chosen implementation', async () => {
    mockFetch.mockResolvedValue(json({}));
    await experimentResponsesAPI
      .refresh(
        id,
        { run_ids: [other], spec_version_ids: [id], retry_failed: true },
        'fresh-key',
        `"experiment:${id}:4"`
      )
      .catch(() => undefined);
    const [url, config] = mockFetch.mock.calls[0];
    expect(requestUrl(url).path).toBe(`/api/experiments/${id}/responses/refresh`);
    expect(config.method).toBe('POST');
    expect(JSON.parse(config.body)).toEqual({
      run_ids: [other],
      spec_version_ids: [id],
      retry_failed: true,
    });
    expect(new Headers(config.headers).get('If-Match')).toBe(`"experiment:${id}:4"`);
    expect(new Headers(config.headers).get('Idempotency-Key')).toBe('fresh-key');
  });

  it('reads bounded history and an exact execution pair without issuing a write', async () => {
    mockFetch.mockResolvedValue(json({}));
    await experimentResponsesAPI.history(id, other, jobId, 20).catch(() => undefined);
    expect(requestUrl(mockFetch.mock.lastCall![0])).toEqual({
      path: `/api/experiments/${id}/responses/${other}/history`,
      params: { run_id: jobId, offset: '20', limit: '20' },
    });
    await experimentResponsesAPI.diff(id, other, jobId, id, other).catch(() => undefined);
    expect(requestUrl(mockFetch.mock.lastCall![0])).toEqual({
      path: `/api/experiments/${id}/responses/${other}/diff`,
      params: { run_id: jobId, from_execution_id: id, to_execution_id: other },
    });
    expect(mockFetch.mock.calls.every(([, config]) => config.method === 'GET')).toBe(true);
  });
});
