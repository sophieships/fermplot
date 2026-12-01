import { beforeEach, describe, expect, it, vi } from 'vitest';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { jsonResponse } from '@/__tests__/json-response';
// @vitest-environment happy-dom
import { requestUrl } from '@/__tests__/request-url';
import { APIError } from '../../errors';
import type { components } from '../../generated/openapi';
import { experimentsAPI } from '../experiments';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});

const experimentId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';

const experiment = experimentFixture({
  id: experimentId,
  name: 'DOE-1',
  description: 'Two-factor screen',
  status: 'active',
  run_count: 3,
});

const updateReceipt: components['schemas']['CommandReceiptRead'] = {
  receipt_id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb',
  operation: 'experiment.update',
  idempotency_key: 'metadata-edit',
  status_code: 200,
  committed_at: '2026-08-03T00:00:00Z',
  result: {
    kind: 'experiment',
    id: experimentId,
    record_revision: '1',
    context_revision: '0',
  },
};

describe('experimentsAPI', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('lists experiments with the filters the backend supports', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        experiments: [experiment],
        total: 1,
        limit: 50,
        offset: 0,
      })
    );

    const result = await experimentsAPI.list({ status: ['planned', 'completed'], limit: 50 });

    expect(requestUrl(mockFetch.mock.lastCall![0])).toMatchObject({
      path: '/api/experiments',
      params: { status: ['planned', 'completed'], limit: '50' },
    });
    expect(result.experiments[0].name).toBe('DOE-1');
    expect(result.experiments[0].run_count).toBe(3);
  });

  it('reads one experiment by id', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(experiment));

    const result = await experimentsAPI.get(experimentId);

    expect(requestUrl(mockFetch.mock.lastCall![0]).path).toBe(`/api/experiments/${experimentId}`);
    expect(result.description).toBe('Two-factor screen');
  });

  it('rejects a detail timestamp without an offset and names the field', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ ...experiment, started_at: '2026-09-05T00:15:00' })
    );

    await expect(experimentsAPI.get(experimentId)).rejects.toMatchObject({
      name: 'ValidationError',
      errors: { issues: [expect.objectContaining({ path: ['started_at'] })] },
    });
  });

  it('identifies offsetless completion and archive timestamps on list rows', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        experiments: [
          {
            ...experiment,
            completed_at: '2026-09-05T00:15:00',
            archived_at: '2026-09-06T01:10:00',
          },
        ],
        total: 1,
        limit: 50,
        offset: 0,
      })
    );

    await expect(experimentsAPI.list()).rejects.toMatchObject({
      name: 'ValidationError',
      errors: {
        issues: [
          expect.objectContaining({ path: ['experiments', 0, 'completed_at'] }),
          expect.objectContaining({ path: ['experiments', 0, 'archived_at'] }),
        ],
      },
    });
  });

  it('omits untouched metadata, sends edited values, and sends null to clear a field', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(updateReceipt));

    await experimentsAPI.update(
      experimentId,
      { name: 'Glucose screen', description: null },
      'metadata-edit',
      '0'
    );

    const [, request] = mockFetch.mock.lastCall!;
    expect(request.method).toBe('PATCH');
    expect(new Headers(request.headers).get('Idempotency-Key')).toBe('metadata-edit');
    expect(new Headers(request.headers).get('If-Match')).toBe(
      '"experiment:aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa:0"'
    );
    expect(JSON.parse(request.body)).toEqual({ name: 'Glucose screen', description: null });
  });

  it('retries the keyed edit with the same revision, workspace and serialized body', async () => {
    mockFetch
      .mockResolvedValueOnce(jsonResponse({ detail: 'Temporarily unavailable' }, { status: 503 }))
      .mockResolvedValueOnce(jsonResponse(updateReceipt));

    const receipt = await experimentsAPI.update(
      experimentId,
      { program: null },
      'metadata-edit',
      '0',
      {
        workspaceId: 'workspace-a',
        retry: { times: 2, delay: 0 },
      }
    );

    expect(receipt.result.record_revision).toBe('1');
    expect(mockFetch).toHaveBeenCalledTimes(2);
    for (const [, request] of mockFetch.mock.calls) {
      const headers = new Headers(request.headers);
      expect(headers.get('Idempotency-Key')).toBe('metadata-edit');
      expect(headers.get('If-Match')).toBe('"experiment:aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa:0"');
      expect(headers.get('X-Workspace-ID')).toBe('workspace-a');
      expect(JSON.parse(request.body)).toEqual({ program: null });
    }
  });

  it('surfaces a stale edit as an APIError with the server problem code', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse(
        { detail: { code: 'precondition_failed' } },
        { status: 412, statusText: 'Precondition Failed' }
      )
    );

    const update = experimentsAPI.update(experimentId, { name: 'New name' }, 'metadata-edit', '0');

    await expect(update).rejects.toBeInstanceOf(APIError);
    await expect(update).rejects.toMatchObject({
      status: 412,
      message: 'API Error: 412 Precondition Failed',
      body: { detail: { code: 'precondition_failed' } },
    });
  });

  it('reads the normalized legacy status with its preserved original value', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ ...experiment, status: 'legacy', legacy_status: 'draft', editable: false })
    );

    await expect(experimentsAPI.get(experimentId)).resolves.toMatchObject({
      status: 'legacy',
      legacy_status: 'draft',
    });
  });

  it('accepts an experiment with a blank name', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        experiments: [{ ...experiment, name: '' }],
        total: 1,
        limit: 50,
        offset: 0,
      })
    );

    await expect(experimentsAPI.list()).resolves.toMatchObject({
      experiments: [expect.objectContaining({ name: '' })],
    });
  });
});
