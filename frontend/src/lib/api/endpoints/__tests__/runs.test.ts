// @vitest-environment happy-dom

import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  comparisonRequestFixture,
  emptyRunFacets,
  runDataWireFixture,
  runDetailFixture,
} from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import { setAuthMode } from '@/lib/auth-mode';
import {
  FIXTURE_ACQUISITION_ID,
  FIXTURE_SERIES_ID,
  fixtureDescriptor,
  fixtureOrigin,
  fixtureRunSummaryFields,
} from '@/lib/validation/__tests__/series-fixtures';
import { apiClient } from '../../client';
import { APIError, ValidationError } from '../../errors';
import {
  type RunComparisonResponse,
  type RunDetail,
  type RunFacetsResponse,
  type RunListResponse,
  type RunReceipt,
  runsAPI,
} from '../runs';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3100',
    pathname: '/runs',
  },
  writable: true,
});

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const runBId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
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

const comparisonResponse: RunComparisonResponse = {
  quality_exclusions: [],
  eligibility_exclusions: [],
  series_representation: 'acquisition-v2' as const,
  request: comparisonRequestFixture({
    run_ids: [runAId, runBId],
    metrics: ['OD600'],
    alignment: 'relative',
    max_points_per_series: 1000,
    compatibility_mode: 'warn',
  }),
  alignment: {
    mode: 'relative',
    x_field: 'times',
    sparse: true,
    interpolation: 'none',
  },
  quality_filter: ['good', 'suspect'],
  events: {},
  event_alignment: null,
  calculation_version: 1,
  fingerprint: 'b'.repeat(64),
  catalog_fingerprint: 'a'.repeat(64),
  input_revisions: [
    { run_id: runAId, data_revision: '7' },
    { run_id: runBId, data_revision: '11' },
  ],
  runs: [
    {
      ...fixtureRunSummaryFields,
      id: runAId,
      name: 'Run A',
      status: 'completed',
      data_revision: '7',
      created_at: '2026-05-01T00:00:00Z',
    },
    {
      ...fixtureRunSummaryFields,
      id: runBId,
      name: 'Run B',
      status: 'completed',
      data_revision: '11',
      created_at: '2026-05-02T00:00:00Z',
    },
  ],
  metrics: [
    {
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      units: ['AU'],
      measurement_category: 'process_variable',
      run_ids: [runAId, runBId],
    },
  ],
  series: [
    {
      acquisition_id: FIXTURE_ACQUISITION_ID,
      descriptor: fixtureDescriptor(runAId, { unit_symbol: 'AU' }),
      series_id: FIXTURE_SERIES_ID,
      run_id: runAId,
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      observation_origins: [fixtureOrigin()],
      times: [0],
      source_time_hours: [0],
      timestamps: [null],
      values: [0.5],
      qualities: ['good'],
      summary: { last: 0.5, min: 0.5, max: 0.5, mean: 0.5, last_tie_count: 1 },
      original_point_count: 1,
      downsampled: false,
      median_interval_hours: null,
      gap_after: [false],
      frame: 'run_relative',
      anchor_event_type: null,
    },
  ],
  missing_series: [],
  warnings: [],
};

const runDetailResponse = runDetailFixture({
  id: runAId,
  name: 'Run A',
  status: 'completed',
  has_curated_generation: true,
  catalog_fingerprint: 'a'.repeat(64),
  data_revision: '7',
  origin_ts_utc: null,
  origin_kind: null,
  created_at: '2026-08-01T00:00:00Z',
  updated_at: '2026-08-02T00:00:00Z',
});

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

  it('returns a changed response with its ETag', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runDetailResponse, { headers: { ETag: '"r8"' } }));

    const result = await runsAPI.getConditional(runAId, '"r7"');

    expect(result.notModified).toBe(false);
    if (!result.notModified) expect(result.data.data_revision).toBe('7');
    expect(result.etag).toBe('"r8"');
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

  it('sends a bound that carries a time as given', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(emptyRunList));

    await runsAPI.list({ started_after: '2026-10-10T03:00:00Z' });

    const { params } = requestUrl(mockFetch.mock.lastCall![0]);
    expect(params.started_after).toBe('2026-10-10T03:00:00Z');
    expect(params).not.toHaveProperty('started_before');
  });
});

describe('runsAPI.getData', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
    mockFetch.mockResolvedValue(jsonResponse(runDataWireFixture({ run_id: runAId })));
  });

  it('serializes metric selectors as repeated keys with both inclusive bounds', async () => {
    await runsAPI.getData(runAId, {
      max_points: 250,
      quality: 'good,suspect',
      metrics: ['pH', 'DO percent'],
      start_hours: 1.5,
      end_hours: 24,
    });

    expect(requestUrl(mockFetch.mock.lastCall![0])).toMatchObject({
      path: `/api/runs/${runAId}/data`,
      params: {
        max_points: '250',
        quality: 'good,suspect',
        metrics: ['pH', 'DO percent'],
        start_hours: '1.5',
        end_hours: '24',
        series_representation: 'acquisition-v2',
      },
    });
  });

  it('requests acquisition series when no other parameters are supplied', async () => {
    await runsAPI.getData(runAId);

    expect(requestUrl(mockFetch.mock.lastCall![0])).toMatchObject({
      params: { series_representation: 'acquisition-v2' },
    });
  });
});

describe('runsAPI.compare', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('posts a comparison without sending omitted alignment and point limit defaults', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        ...comparisonResponse,
        series: [
          {
            ...comparisonResponse.series[0],
            observation_origins: {
              kind: 'source_cell',
              data_source_id: runAId,
              column_name: 'OD600',
              row_steps: [3],
            },
          },
        ],
      })
    );

    const request = {
      run_ids: [runAId, runBId],
      metrics: ['OD600'],
    };

    const result = await runsAPI.compare(request);

    expect(requestUrl(mockFetch.mock.lastCall![0]).path).toBe('/api/runs/compare');
    expect(JSON.parse(mockFetch.mock.lastCall![1].body)).toEqual({
      series_representation: 'acquisition-v2',
      run_ids: ['aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'],
      metrics: ['OD600'],
      compatibility_mode: 'warn',
    });
    expect(result.series[0].values[0]).toBe(0.5);
    expect(result.series[0].observation_origins).toEqual([
      { kind: 'source_cell', data_source_id: runAId, column_name: 'OD600', row_index: 3 },
    ]);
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

  it('patches the run route with the parsed body and the idempotency key', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runReceipt('run.update')));

    const result = await runsAPI.update(
      runAId,
      { name: '  Renamed run  ', description: 'A description', change_reason: 'correction' },
      'ui-rename'
    );

    expect(requestUrl(mockFetch.mock.lastCall![0]).path).toBe(`/api/runs/${runAId}`);
    expect(JSON.parse(String(mockFetch.mock.lastCall![1]?.body))).toEqual({
      name: 'Renamed run',
      description: 'A description',
      change_reason: 'correction',
    });
    expect(new Headers(mockFetch.mock.lastCall![1]?.headers).get('Idempotency-Key')).toBe(
      'ui-rename'
    );
    expect(result.result).toEqual({ kind: 'run', id: runAId, data_revision: '3' });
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

  it('encodes the run id into the path', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runReceipt('run.update')));

    await runsAPI.update('a/b?c', { status: 'completed', change_reason: 'correction' }, 'ui-key');

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/runs/a%2Fb%3Fc',
      expect.any(Object)
    );
  });

  it('measures the name the server will see, not the one that was typed', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runReceipt('run.update')));

    await runsAPI.update(
      runAId,
      { name: `${'a'.repeat(255)}   `, change_reason: 'correction' },
      'ui-key'
    );

    expect(mockFetch).toHaveBeenCalledWith(
      expect.any(String),
      expect.objectContaining({
        body: JSON.stringify({ name: 'a'.repeat(255), change_reason: 'correction' }),
      })
    );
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

describe('runsAPI.get', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('rejects with the APIError of a missing run', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({ detail: 'Run not found' }, { status: 404 }));
    const result = runsAPI.get(runAId);
    await expect(result).rejects.toBeInstanceOf(APIError);
    await expect(result).rejects.toMatchObject({
      status: 404,
      body: { detail: 'Run not found' },
    });
  });

  it('lets the retry policy recover from malformed JSON in a successful response', async () => {
    mockFetch
      .mockResolvedValueOnce(new Response('{', { headers: { 'Content-Type': 'application/json' } }))
      .mockResolvedValueOnce(jsonResponse(runDetailResponse));
    const shouldRetry = vi.fn(
      (error: unknown, attempt: number) => error instanceof SyntaxError && attempt === 1
    );

    await expect(
      runsAPI.get(runAId, { retry: { times: 2, delay: 0, shouldRetry } })
    ).resolves.toMatchObject({ name: 'Run A', data_revision: '7' });
    expect(shouldRetry).toHaveBeenCalledExactlyOnceWith(expect.any(SyntaxError), 1);
    expect(mockFetch).toHaveBeenCalledTimes(2);
  });

  it('resolves to null for a 204', async () => {
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 204 }));

    await expect(runsAPI.get(runAId)).resolves.toBeNull();
  });

  it('returns text for a non-JSON 200', async () => {
    mockFetch.mockResolvedValueOnce(new Response('run detail in plain text'));

    await expect(runsAPI.get(runAId)).resolves.toBe('run detail in plain text');
  });

  it('returns empty text for a 304 from a plain GET', async () => {
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 304 }));

    await expect(runsAPI.get(runAId)).resolves.toBe('');
  });

  it('throws APIError with the final problem after an eligible retry', async () => {
    mockFetch
      .mockResolvedValueOnce(new Response('Unavailable', { status: 503 }))
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { code: 'run_not_found' } },
          { status: 404, statusText: 'Not Found' }
        )
      );

    const result = runsAPI.get(runAId, { retry: { times: 2, delay: 0 } });
    await expect(result).rejects.toBeInstanceOf(APIError);
    await expect(result).rejects.toMatchObject({
      status: 404,
      statusText: 'Not Found',
      body: { detail: { code: 'run_not_found' } },
    });
    expect(mockFetch).toHaveBeenCalledTimes(2);
  });

  it.each(['archived', 'draft'] as const)('returns a run whose status is %s', async (status) => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        ...runDetailResponse,
        status,
      } satisfies RunDetail)
    );

    await expect(runsAPI.get(runAId)).resolves.toMatchObject({ status });
  });
});

describe('runsAPI.archive', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('deletes the run route with the key and the reason and answers the receipt', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runReceipt('run.archive')));

    const result = await runsAPI.archive(
      runAId,
      'ui-archive',
      { change_reason: 'cleanup', change_reason_note: 'Superseded' },
      'Superseded'
    );

    const request = requestUrl(mockFetch.mock.lastCall![0]);
    expect(request.path).toBe(`/api/runs/${runAId}`);
    expect(request.params).toEqual({
      change_reason: 'cleanup',
      change_reason_note: 'Superseded',
      reason: 'Superseded',
    });
    expect(mockFetch.mock.lastCall![1].method).toBe('DELETE');
    expect(new Headers(mockFetch.mock.lastCall![1].headers).get('Idempotency-Key')).toBe(
      'ui-archive'
    );
    expect(result.operation).toBe('run.archive');
  });

  it('encodes the run id into the path', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runReceipt('run.archive')));

    await runsAPI.archive('a/b?c', 'ui-key', { change_reason: 'cleanup' });

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/runs/a%2Fb%3Fc?change_reason=cleanup',
      expect.any(Object)
    );
  });
});
