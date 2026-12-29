import { beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import { jsonResponse as json } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import { run, study, summary } from '@/features/experiments/__tests__/study-results-fixtures';
import { TimeoutError } from '../../errors';
import { studyResultsAPI } from '../study-results';

const id = 'aaaaaaaa-1111-4222-8333-444444444444';
const other = 'bbbbbbbb-1111-4222-8333-444444444444';
const mockFetch = vi.fn();

beforeEach(() => {
  vi.stubGlobal('fetch', mockFetch);
  mockFetch.mockReset();
});

it.each([
  ['Effects', () => studyResultsAPI.effects(id)],
  [
    'prediction',
    () => studyResultsAPI.effectsPrediction(id, { response_id: other, setting: [`${id}:2`] }),
  ],
] as const)('gives the %s read 90 seconds before it times out', async (_name, read) => {
  vi.useFakeTimers();
  onTestFinished(() => void vi.useRealTimers());
  mockFetch.mockReturnValue(new Promise(() => undefined));
  const settled = vi.fn();
  read().catch(settled);
  await vi.advanceTimersByTimeAsync(89_999);
  expect(settled).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(1);
  expect(settled).toHaveBeenCalledWith(expect.any(TimeoutError));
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
