import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse as json } from '@/__tests__/json-response';
import { job, spec } from '@/features/experiments/__tests__/study-results-fixtures';
import { APIError } from '../../errors';
import { experimentResponsesAPI, type ResponsePage } from '../experiment-responses';
import { responsePreviewAPI } from '../response-preview';

const id = 'aaaaaaaa-1111-4222-8333-444444444444';
const jobId = 'cccccccc-1111-4222-8333-444444444444';
const mockFetch = vi.fn();

beforeEach(() => {
  vi.stubGlobal('fetch', mockFetch);
  mockFetch.mockReset();
});

describe('response versioned reads', () => {
  const page: ResponsePage = { responses: [], total: 0, limit: 20, offset: 0 };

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
  it('refuses a job ETag that is not a job control revision', async () => {
    mockFetch.mockResolvedValue(
      json(job({ etag: '"experiment:aaaaaaaa-1111-4222-8333-444444444444:4"' }))
    );
    await expect(experimentResponsesAPI.job(jobId)).rejects.toThrow('Response validation failed');
  });
});

describe('response refresh and history boundary', () => {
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
