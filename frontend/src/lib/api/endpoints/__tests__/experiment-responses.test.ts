import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse as json } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import {
  historyEntry,
  job,
  jobReceipt,
  recomputeReceipt,
  spec,
} from '@/features/experiments/__tests__/study-results-fixtures';
import { APIError, ValidationError } from '../../errors';
import type { components } from '../../generated/openapi';
import type { RequestConfig } from '../../types';
import {
  experimentResponsesAPI,
  type JobCommandReceipt,
  type ResponseDiff,
  type ResponsePage,
} from '../experiment-responses';
import { responsePreviewAPI } from '../response-preview';

const id = 'aaaaaaaa-1111-4222-8333-444444444444';
const other = 'bbbbbbbb-1111-4222-8333-444444444444';
const jobId = 'cccccccc-1111-4222-8333-444444444444';
const mockFetch = vi.fn();

beforeEach(() => {
  vi.stubGlobal('fetch', mockFetch);
  mockFetch.mockReset();
});

describe('response versioned reads', () => {
  const page: ResponsePage = { responses: [], total: 0, limit: 20, offset: 0 };

  it('returns the strong study ETag for the next write and keeps explicit request headers', async () => {
    mockFetch.mockResolvedValue(
      json(page, { headers: { ETag: 'W/"experiment:aaaaaaaa-1111-4222-8333-444444444444:7"' } })
    );
    const result = await experimentResponsesAPI.list(
      id,
      { include_retired: false, offset: 20 },
      { headers: { 'If-None-Match': '"earlier"' } }
    );
    expect(result.etag).toBe('"experiment:aaaaaaaa-1111-4222-8333-444444444444:7"');
    const [url, config] = mockFetch.mock.calls[0];
    expect(requestUrl(url)).toEqual({
      path: '/api/experiments/aaaaaaaa-1111-4222-8333-444444444444/responses',
      params: { include_retired: 'false', offset: '20' },
    });
    expect(new Headers(config.headers).get('If-None-Match')).toBe('"earlier"');
  });

  it.each([
    [200, '"experiment:bbbbbbbb-1111-4222-8333-444444444444:7"'],
    [200, '"experiment:aaaaaaaa-1111-4222-8333-444444444444:07"'],
    [304, '"experiment:aaaaaaaa-1111-4222-8333-444444444444:7"'],
  ])('refuses an unusable experiment revision (%s, %s)', async (status, etag) => {
    mockFetch.mockResolvedValue(
      status === 304
        ? new Response(null, { status, headers: { etag } })
        : json(page, { headers: { etag } })
    );
    await expect(experimentResponsesAPI.list(id)).rejects.toThrow(
      'The design response did not include a current experiment revision.'
    );
  });
});

describe('response job commands', () => {
  it('cancels at the job control ETag with an idempotency key', async () => {
    mockFetch.mockResolvedValue(json(jobReceipt()));
    await experimentResponsesAPI.cancelJob(
      jobId,
      'ui-key',
      '"response_job:cccccccc-1111-4222-8333-444444444444:4"'
    );
    const [url, config] = mockFetch.mock.calls[0];
    expect(requestUrl(url).path).toBe(
      '/api/response-jobs/cccccccc-1111-4222-8333-444444444444/cancel'
    );
    expect(new Headers(config.headers).get('If-Match')).toBe(
      '"response_job:cccccccc-1111-4222-8333-444444444444:4"'
    );
    expect(new Headers(config.headers).get('Idempotency-Key')).toBe('ui-key');
    expect(new Headers(config.headers).get('Content-Type')).toBe('application/json');
    expect(config.body).toBe('{}');
  });

  it('refuses a job ETag that is not a job control revision', async () => {
    mockFetch.mockResolvedValue(
      json(job({ etag: '"experiment:aaaaaaaa-1111-4222-8333-444444444444:4"' }))
    );
    await expect(experimentResponsesAPI.job(jobId)).rejects.toThrow('Response validation failed');
  });

  it('filters the job list by state and pages it', async () => {
    mockFetch.mockResolvedValue(json({ jobs: [job()], total: 51, offset: 50, limit: 50 }));
    await experimentResponsesAPI.jobs(id, { offset: 50, limit: 50, state: 'running' });
    expect(requestUrl(mockFetch.mock.lastCall![0])).toMatchObject({
      path: '/api/experiments/aaaaaaaa-1111-4222-8333-444444444444/response-jobs',
      params: { offset: '50', limit: '50', state: 'running' },
    });
  });
});

describe.each([
  {
    name: 'job detail',
    read: async (config?: RequestConfig) => (await experimentResponsesAPI.job(jobId, config)).etag,
    body: (etag: unknown) => ({ ...job(), etag }),
    path: ['etag'],
  },
  {
    name: 'job page',
    read: async (config?: RequestConfig) =>
      (await experimentResponsesAPI.jobs(id, { offset: 0, limit: 50 }, config)).jobs[0].etag,
    body: (etag: unknown) => ({ jobs: [{ ...job(), etag }], total: 1, offset: 0, limit: 50 }),
    path: ['jobs', 0, 'etag'],
  },
])('$name control ETag', ({ read, body, path }) => {
  it('retries a malformed ETag and returns the next valid tag', async () => {
    mockFetch
      .mockResolvedValueOnce(json(body('"experiment:aaaaaaaa-1111-4222-8333-444444444444:4"')))
      .mockResolvedValueOnce(json(body('"response_job:cccccccc-1111-4222-8333-444444444444:5"')));
    await expect(
      read({
        retry: { times: 2, delay: 0, shouldRetry: (failure) => failure instanceof ValidationError },
      })
    ).resolves.toBe('"response_job:cccccccc-1111-4222-8333-444444444444:5"');
    expect(mockFetch).toHaveBeenCalledTimes(2);
  });

  it('reports the ETag field when it receives a one-element array', async () => {
    mockFetch.mockResolvedValueOnce(
      json(body(['"response_job:cccccccc-1111-4222-8333-444444444444:5"']))
    );
    await expect(read()).rejects.toMatchObject({
      name: 'ValidationError',
      message: 'Response validation failed',
      errors: { issues: [{ code: 'invalid_type', path }] },
    });
  });
});

describe('response refresh and history boundary', () => {
  it('posts a bounded refresh with current experiment authority and no caller-chosen implementation', async () => {
    const receipt: JobCommandReceipt = {
      ...recomputeReceipt(),
      operation: 'experiment.responses.refresh',
    };
    mockFetch
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(json(receipt, { status: 202 }));
    await experimentResponsesAPI.refresh(
      id,
      { run_ids: [other], spec_version_ids: [id], retry_failed: true },
      'fresh-key',
      '"experiment:aaaaaaaa-1111-4222-8333-444444444444:4"',
      { retry: { times: 2, delay: 0 } }
    );
    expect(mockFetch).toHaveBeenCalledTimes(2);
    for (const [url, config] of mockFetch.mock.calls) {
      expect(requestUrl(url).path).toBe(
        '/api/experiments/aaaaaaaa-1111-4222-8333-444444444444/responses/refresh'
      );
      expect(config.method).toBe('POST');
      expect(JSON.parse(config.body)).toEqual({
        run_ids: ['bbbbbbbb-1111-4222-8333-444444444444'],
        spec_version_ids: ['aaaaaaaa-1111-4222-8333-444444444444'],
        retry_failed: true,
      });
      expect(new Headers(config.headers).get('If-Match')).toBe(
        '"experiment:aaaaaaaa-1111-4222-8333-444444444444:4"'
      );
      expect(new Headers(config.headers).get('Idempotency-Key')).toBe('fresh-key');
    }
  });

  it('reads bounded history and an exact execution pair without issuing a write', async () => {
    const entry = historyEntry();
    const history: components['schemas']['ResponseHistoryPage'] = {
      experiment_id: id,
      response_id: other,
      run_id: jobId,
      entries: [entry],
      total: 21,
      offset: 20,
      limit: 20,
    };
    const diff: ResponseDiff = {
      experiment_id: id,
      response_id: other,
      run_id: jobId,
      before: entry,
      after: entry,
      scientific_changed: false,
      scientific_changes: [],
      metadata_changes: [],
    };
    mockFetch.mockResolvedValueOnce(json(history)).mockResolvedValueOnce(json(diff));
    await experimentResponsesAPI.history(id, other, jobId, 20);
    expect(requestUrl(mockFetch.mock.lastCall![0])).toEqual({
      path: '/api/experiments/aaaaaaaa-1111-4222-8333-444444444444/responses/bbbbbbbb-1111-4222-8333-444444444444/history',
      params: { run_id: 'cccccccc-1111-4222-8333-444444444444', offset: '20', limit: '20' },
    });
    await experimentResponsesAPI.diff(id, other, jobId, id, other);
    expect(requestUrl(mockFetch.mock.lastCall![0])).toEqual({
      path: '/api/experiments/aaaaaaaa-1111-4222-8333-444444444444/responses/bbbbbbbb-1111-4222-8333-444444444444/diff',
      params: {
        run_id: 'cccccccc-1111-4222-8333-444444444444',
        from_execution_id: 'aaaaaaaa-1111-4222-8333-444444444444',
        to_execution_id: 'bbbbbbbb-1111-4222-8333-444444444444',
      },
    });
    expect(mockFetch.mock.calls.every(([, config]) => config.method === 'GET')).toBe(true);
  });

  it('keeps the preview refusal and sends the normalized request only once', async () => {
    mockFetch.mockResolvedValue(
      json({ detail: { code: 'preview_busy' } }, { status: 503, statusText: 'Service Unavailable' })
    );
    const result = responsePreviewAPI.preview(
      id,
      {
        run_id: jobId,
        spec: {
          ...spec,
          input: { ...spec.input, source_kind: 'assay_results', assay_method: '  Plate reader  ' },
        },
      },
      { retry: { times: 2, delay: 0 } }
    );
    await expect(result).rejects.toBeInstanceOf(APIError);
    await expect(result).rejects.toMatchObject({
      status: 503,
      message: 'API Error: 503 Service Unavailable',
      body: { detail: { code: 'preview_busy' } },
    });
    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(JSON.parse(mockFetch.mock.calls[0][1].body).spec.input.assay_method).toBe(
      'Plate reader'
    );
  });
});
