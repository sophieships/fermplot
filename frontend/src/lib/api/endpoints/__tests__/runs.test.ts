import { jsonResponse } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import {
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  FIXTURE_SERIES_ID,
  fixtureOrigin,
  fixtureRunReadFields,
} from '@/lib/validation/__tests__/series-fixtures';
// @vitest-environment happy-dom
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { ValidationError } from '../../errors';
import { runsAPI } from '../runs';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3100',
  },
  writable: true,
});

const runAId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const runBId = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

function runReceipt(operation: 'run.update' | 'run.archive') {
  return {
    receipt_id: 'cccccccc-cccc-4ccc-8ccc-cccccccccccc',
    operation,
    idempotency_key: 'ui-key',
    status_code: 200,
    committed_at: '2026-08-01T00:00:00Z',
    result: { kind: 'run', id: runAId, data_revision: '3' },
  };
}

const comparisonResponse = {
  quality_exclusions: [],
  eligibility_exclusions: [],
  series_representation: 'acquisition-v1' as const,
  request: {
    series_representation: 'acquisition-v1' as const,
    run_ids: [runAId, runBId],
    metrics: ['OD600'],
    alignment: 'relative',
    max_points_per_series: 1000,
    compatibility_mode: 'warn',
  },
  alignment: {
    mode: 'relative',
    x_field: 'times',
    sparse: true,
    interpolation: 'none',
  },
  quality_filter: ['good', 'suspect'],
  events: {},
  fingerprint: 'b'.repeat(64),
  catalog_fingerprint: 'a'.repeat(64),
  input_revisions: [
    { run_id: runAId, data_revision: '7' },
    { run_id: runBId, data_revision: '11' },
  ],
  runs: [
    {
      id: runAId,
      name: 'Run A',
      status: 'completed',
      catalog_fingerprint: 'a'.repeat(64),
      data_revision: '7',
      created_at: '2026-05-01T00:00:00Z',
    },
    {
      id: runBId,
      name: 'Run B',
      status: 'completed',
      catalog_fingerprint: 'a'.repeat(64),
      data_revision: '11',
      created_at: '2026-05-02T00:00:00Z',
    },
  ],
  metrics: [
    {
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      units: ['AU'],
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
      timestamps: [null],
      values: [0.5],
      qualities: ['good'],
      original_point_count: 1,
      downsampled: false,
      median_interval_hours: null,
      gap_after: [false],
      frame: 'run_relative',
    },
  ],
  missing_series: [],
  warnings: [],
};

const runDataResponse = {
  ...fixtureRunReadFields,
  quality_exclusions: [],
  run_id: runAId,
  catalog_fingerprint: 'a'.repeat(64),
  data_revision: '7',
  origin_ts_utc: null,
  origin_kind: null,
  samples: [],
  assay_results: [],
  sample_total: 0,
  assay_result_total: 0,
  assay_censored_results: [],
  assay_censored_total: 0,
  events: [],
  phases: [],
  metric_definitions: [],
  unified_time: [],
  variables: [],
  quality_filter: ['good', 'suspect'],
  downsampled: false,
  downsample_method: null,
  warnings: [],
};

const runDetailResponse = {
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
};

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

  it('validates a changed response and retains its ETag', async () => {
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
  const emptyFacet = { buckets: [], missing_count: 0 };

  beforeAll(() => {
    process.env.TZ = 'America/Los_Angeles';
  });
  afterAll(() => {
    if (hostZone === undefined) delete process.env.TZ;
    else process.env.TZ = hostZone;
  });
  beforeEach(() => mockFetch.mockReset());

  it('sends a picked day as the reader\'s local midnights', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({ runs: [], total: 0, limit: 25, offset: 0 }));

    await runsAPI.list({ started_after: '2026-10-10', started_before: '2026-10-10', limit: 25 });

    expect(requestUrl(mockFetch.mock.lastCall![0]).params).toMatchObject({
      started_after: '2026-10-10T07:00:00.000Z',
      started_before: '2026-10-11T07:00:00.000Z',
    });
  });

  it('ends a day that leaves daylight time at the next local midnight', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({ runs: [], total: 0, limit: 25, offset: 0 }));

    await runsAPI.list({ started_after: '2026-11-01', started_before: '2026-11-01' });

    expect(requestUrl(mockFetch.mock.lastCall![0]).params).toMatchObject({
      started_after: '2026-11-01T07:00:00.000Z',
      started_before: '2026-11-02T08:00:00.000Z',
    });
  });

  it('applies the same day to the facet counts', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        facets: Object.fromEntries(
          [
            'program',
            'site',
            'scale_l',
            'organism',
            'product',
            'model_key',
            'operation_mode',
            'anomaly_profile',
            'campaign',
            'seed',
            'tags',
          ].map((field) => [field, emptyFacet])
        ),
        total: 0,
      })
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
    mockFetch.mockResolvedValueOnce(jsonResponse({ runs: [], total: 0, limit: 25, offset: 0 }));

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
    mockFetch.mockResolvedValue(jsonResponse(runDataResponse));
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
        series_representation: 'acquisition-v1',
      },
    });
  });

  it('requests acquisition series when no other parameters are supplied', async () => {
    await runsAPI.getData(runAId);

    expect(requestUrl(mockFetch.mock.lastCall![0])).toMatchObject({
      params: { series_representation: 'acquisition-v1' },
    });
  });
});

describe('runsAPI.compare', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('posts comparison requests to the backend-backed runs route', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(comparisonResponse));

    const request = {
      run_ids: [runAId, runBId],
      metrics: ['OD600'],
      alignment: 'relative' as const,
    };

    const result = await runsAPI.compare(request);

    expect(requestUrl(mockFetch.mock.lastCall![0]).path).toBe('/api/runs/compare');
    expect(JSON.parse(mockFetch.mock.lastCall![1].body)).toEqual({
      series_representation: 'acquisition-v1',
      ...request,
      compatibility_mode: 'warn',
    });
    expect(result.series[0].values[0]).toBe(0.5);
  });

  it('validates requests before sending them', async () => {
    await expect(runsAPI.compare({ run_ids: ['run-a'] })).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('validates comparison responses from the backend', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        ...comparisonResponse,
        series: [
          {
            ...comparisonResponse.series[0],
            values: [0.5, 0.6],
          },
        ],
      })
    );

    await expect(runsAPI.compare({ run_ids: [runAId, runBId] })).rejects.toThrow(ValidationError);
  });
});

describe('runsAPI.update', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('patches the run route with the parsed body and the idempotency key', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runReceipt('run.update')));

    const result = await runsAPI.update(
      runAId,
      { name: '  Renamed run  ', description: 'A description' },
      'ui-rename'
    );

    expect(requestUrl(mockFetch.mock.lastCall![0]).path).toBe(`/api/runs/${runAId}`);
    expect(JSON.parse(mockFetch.mock.lastCall![1].body)).toEqual({
      name: 'Renamed run',
      description: 'A description',
    });
    expect(new Headers(mockFetch.mock.lastCall![1].headers).get('Idempotency-Key')).toBe(
      'ui-rename'
    );
    expect(result.result).toEqual({ kind: 'run', id: runAId, data_revision: '3' });
  });

  it('encodes the run id into the path', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runReceipt('run.update')));

    await runsAPI.update('a/b?c', { status: 'completed' }, 'ui-key');

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/runs/a%2Fb%3Fc',
      expect.any(Object)
    );
  });

  it('measures the name the server will see, not the one that was typed', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runReceipt('run.update')));

    await runsAPI.update(runAId, { name: `${'a'.repeat(255)}   ` }, 'ui-key');

    expect(mockFetch).toHaveBeenCalledWith(
      expect.any(String),
      expect.objectContaining({ body: JSON.stringify({ name: 'a'.repeat(255) }) })
    );
  });

  it.each([
    ['an empty body', {}],
    ['a body whose only key is explicitly undefined', { name: undefined }],
    ['a name the server would refuse as too long', { name: 'a'.repeat(256) }],
    ['a blank rename', { name: '   ' }],
    ['a status the PATCH route does not accept', { status: 'archived' }],
    ['an unknown field the server would 422', { nickname: 'x' }],
  ])('rejects %s before reaching the network', async (_name, body) => {
    await expect(
      runsAPI.update(runAId, body as unknown as { name: string }, 'ui-key')
    ).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('rejects an answer that is not a run receipt', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runDetailResponse));

    await expect(runsAPI.update(runAId, { name: 'Renamed' }, 'ui-key')).rejects.toThrow(
      ValidationError
    );
  });
});

describe('runsAPI.get', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it.each(['archived', 'draft'])('parses a run whose status is %s', async (status) => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        ...runDetailResponse,
        status,
      })
    );

    await expect(runsAPI.get(runAId)).resolves.toMatchObject({ status });
  });

  it('exposes the wire `metadata` bag as run_metadata', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        ...runDetailResponse,
        status: 'completed',
        metadata: { site: 'Singapore MSAT', scale_l: 2.0 },
      })
    );

    await expect(runsAPI.get(runAId)).resolves.toMatchObject({
      run_metadata: { site: 'Singapore MSAT', scale_l: 2.0 },
    });
  });
});

describe('runsAPI.archive', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('deletes the run route with the key and the reason and answers the receipt', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runReceipt('run.archive')));

    const result = await runsAPI.archive(runAId, 'ui-archive', 'Superseded');

    const request = requestUrl(mockFetch.mock.lastCall![0]);
    expect(request.path).toBe(`/api/runs/${runAId}`);
    expect(request.params.reason).toBe('Superseded');
    expect(mockFetch.mock.lastCall![1].method).toBe('DELETE');
    expect(new Headers(mockFetch.mock.lastCall![1].headers).get('Idempotency-Key')).toBe(
      'ui-archive'
    );
    expect(result.operation).toBe('run.archive');
  });

  it('encodes the run id into the path', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(runReceipt('run.archive')));

    await runsAPI.archive('a/b?c', 'ui-key');

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/runs/a%2Fb%3Fc',
      expect.any(Object)
    );
  });
});
