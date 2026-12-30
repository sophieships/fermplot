// @vitest-environment happy-dom

import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { emptyRunFacets } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import { setAuthMode } from '@/lib/auth-mode';
import { apiClient } from '../../client';
import { ValidationError } from '../../errors';
import { type RunFacetsResponse, type RunListResponse, type RunReceipt, runsAPI } from '../runs';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3100',
    pathname: '/runs',
  },
  writable: true,
});

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const emptyRunList: RunListResponse = { runs: [], total: 0, limit: 25, offset: 0 };

function runReceipt(operation: 'run.update' | 'run.archive'): RunReceipt {
  return {
    receipt_id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    operation,
    idempotency_key: 'ui-key',
    status_code: 200,
    committed_at: '2026-08-01T00:00:00Z',
    result: { kind: 'run', id: runAId, data_revision: '3' },
  };
}

describe('runsAPI.getConditional', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => mockFetch.mockReset());

  it('sends the prior ETag and accepts an empty 304 response', async () => {
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 304, headers: { ETag: '"r7"' } }));

    const result = await runsAPI.getConditional(runAId, '"r7"');

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/runs/${runAId}`,
      expect.objectContaining({ headers: expect.any(Headers) })
    );
    const request = mockFetch.mock.calls[0][1] as RequestInit;
    expect(new Headers(request.headers).get('If-None-Match')).toBe('"r7"');
    expect(result).toEqual({ notModified: true, etag: '"r7"' });
  });
});

describe('runsAPI started bounds', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;
  const hostZone = process.env.TZ;

  beforeAll(() => {
    process.env.TZ = 'America/Los_Angeles';
  });
  afterAll(() => {
    if (hostZone === undefined) delete process.env.TZ;
    else process.env.TZ = hostZone;
  });
  beforeEach(() => mockFetch.mockReset());

  it("sends a picked day as the reader's local midnights", async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(emptyRunList));

    await runsAPI.list({ started_after: '2026-10-10', started_before: '2026-10-10', limit: 25 });

    expect(requestUrl(mockFetch.mock.lastCall![0]).params).toMatchObject({
      started_after: '2026-10-10T07:00:00.000Z',
      started_before: '2026-10-11T07:00:00.000Z',
    });
  });

  it('ends a day that leaves daylight time at the next local midnight', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(emptyRunList));

    await runsAPI.list({ started_after: '2026-11-01', started_before: '2026-11-01' });

    expect(requestUrl(mockFetch.mock.lastCall![0]).params).toMatchObject({
      started_after: '2026-11-01T07:00:00.000Z',
      started_before: '2026-11-02T08:00:00.000Z',
    });
  });

  it('applies the same day to the facet counts', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ facets: emptyRunFacets, total: 0 } satisfies RunFacetsResponse)
    );

    await runsAPI.facets({ started_after: '2026-10-10', started_before: '2026-10-10' });

    expect(requestUrl(mockFetch.mock.lastCall![0])).toMatchObject({
      path: '/api/runs/facets',
      params: {
        started_after: '2026-10-10T07:00:00.000Z',
        started_before: '2026-10-11T07:00:00.000Z',
      },
    });
  });
});

describe('runsAPI.compare', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('validates requests before sending them', async () => {
    await expect(runsAPI.compare({ run_ids: ['run-a'] })).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });
});

describe('runsAPI.update', () => {
  const mockFetch = vi.mocked(global.fetch);

  beforeEach(() => {
    mockFetch.mockReset();
  });

  afterEach(() => {
    apiClient.setActiveWorkspace(null);
  });

  it('replays a PATCH with the same body, workspace, and receipt key after refresh', async () => {
    setAuthMode('jwt');
    apiClient.setActiveWorkspace('workspace-a');
    mockFetch
      .mockResolvedValueOnce(jsonResponse({ detail: 'Session expired' }, { status: 401 }))
      .mockImplementationOnce(async () => {
        apiClient.setActiveWorkspace('workspace-b');
        return new Response(null, { status: 204 });
      })
      .mockResolvedValueOnce(jsonResponse(runReceipt('run.update')));

    await runsAPI.update(
      runAId,
      { name: 'Renamed after refresh', change_reason: 'correction' },
      'ui-rename'
    );

    expect(mockFetch).toHaveBeenCalledTimes(3);
    expect(mockFetch).toHaveBeenNthCalledWith(
      2,
      '/api/auth/refresh',
      expect.objectContaining({ method: 'POST' })
    );
    for (const index of [0, 2]) {
      const [url, request] = mockFetch.mock.calls[index] ?? [];
      expect(url).toBe('http://localhost:3100/api/runs/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa');
      expect(request?.method).toBe('PATCH');
      expect(new Headers(request?.headers).get('X-Workspace-ID')).toBe('workspace-a');
      expect(new Headers(request?.headers).get('Idempotency-Key')).toBe('ui-rename');
      expect(JSON.parse(String(request?.body))).toEqual({
        name: 'Renamed after refresh',
        change_reason: 'correction',
      });
    }
  });

  it.each([
    ['an empty body', {}],
    ['a body with only change_reason', { change_reason: 'correction' }],
    ['a body without change_reason', { name: 'Valid name' }],
    ['other without a note', { name: 'Valid name', change_reason: 'other' }],
    [
      'a body whose only key is explicitly undefined',
      { name: undefined, change_reason: 'correction' },
    ],
    [
      'a name the server would refuse as too long',
      { name: 'a'.repeat(256), change_reason: 'correction' },
    ],
    ['a blank rename', { name: '   ', change_reason: 'correction' }],
    [
      'a status the PATCH route does not accept',
      { status: 'archived', change_reason: 'correction' },
    ],
    ['an unknown field the server would 422', { nickname: 'x', change_reason: 'correction' }],
  ])('rejects %s before reaching the network', async (_name, body) => {
    await expect(
      runsAPI.update(runAId, body as unknown as Parameters<typeof runsAPI.update>[1], 'ui-key')
    ).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });
});
