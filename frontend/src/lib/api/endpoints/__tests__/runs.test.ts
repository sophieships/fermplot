import {
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  FIXTURE_SERIES_ID,
  fixtureOrigin,
  fixtureRunReadFields,
} from '@/lib/validation/__tests__/series-fixtures';
// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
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
    x_field: 'time_hours',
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
      points: [
        {
          observation_origin: fixtureOrigin(),
          time_hours: 0,
          value: 0.5,
          quality: 'good',
        },
      ],
      point_count: 1,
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
    mockFetch.mockResolvedValueOnce(
      new Response(JSON.stringify(runDetailResponse), {
        status: 200,
        headers: { 'Content-Type': 'application/json', ETag: '"r8"' },
      })
    );

    const result = await runsAPI.getConditional(runAId, '"r7"');

    expect(result.notModified).toBe(false);
    if (!result.notModified) expect(result.data.data_revision).toBe('7');
    expect(result.etag).toBe('"r8"');
  });
});

describe('runsAPI.getData', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
    mockFetch.mockResolvedValue(
      new Response(JSON.stringify(runDataResponse), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );
  });

  it('serializes metric selectors as repeated keys with both inclusive bounds', async () => {
    await runsAPI.getData(runAId, {
      max_points: 250,
      quality: 'good,suspect',
      metrics: ['pH', 'DO percent'],
      start_hours: 1.5,
      end_hours: 24,
    });

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/runs/${runAId}/data?max_points=250&quality=good%2Csuspect&metrics=pH&metrics=DO+percent&start_hours=1.5&end_hours=24&series_representation=acquisition-v1`,
      expect.any(Object)
    );
  });

  it('requests acquisition series when no other parameters are supplied', async () => {
    await runsAPI.getData(runAId);

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/runs/${runAId}/data?series_representation=acquisition-v1`,
      expect.any(Object)
    );
  });
});

describe('runsAPI.compare', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('posts comparison requests to the backend-backed runs route', async () => {
    mockFetch.mockResolvedValueOnce(
      new Response(JSON.stringify(comparisonResponse), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    const request = {
      run_ids: [runAId, runBId],
      metrics: ['OD600'],
      alignment: 'relative' as const,
    };

    const result = await runsAPI.compare(request);

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/runs/compare',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({
          series_representation: 'acquisition-v1',
          ...request,
          compatibility_mode: 'warn',
        }),
      })
    );
    expect(result.series[0].points[0].value).toBe(0.5);
  });

  it('validates requests before sending them', async () => {
    await expect(runsAPI.compare({ run_ids: ['run-a'] })).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('validates comparison responses from the backend', async () => {
    mockFetch.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          ...comparisonResponse,
          series: [
            {
              ...comparisonResponse.series[0],
              point_count: 99,
            },
          ],
        }),
        {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }
      )
    );

    await expect(runsAPI.compare({ run_ids: [runAId, runBId] })).rejects.toThrow(ValidationError);
  });
});

describe('runsAPI.update', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  const runDetail = {
    id: runAId,
    name: 'Renamed run',
    description: 'A description',
    status: 'completed',
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '7',
    origin_ts_utc: null,
    origin_kind: null,
    created_at: '2026-08-01T00:00:00Z',
    updated_at: '2026-08-02T00:00:00Z',
  };

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('patches the run route with the parsed body', async () => {
    mockFetch.mockResolvedValueOnce(
      new Response(JSON.stringify(runDetail), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    const result = await runsAPI.update(runAId, {
      name: '  Renamed run  ',
      description: 'A description',
    });

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/runs/${runAId}`,
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({ name: 'Renamed run', description: 'A description' }),
      })
    );
    expect(result.name).toBe('Renamed run');
  });

  it('encodes the run id into the path', async () => {
    mockFetch.mockResolvedValueOnce(
      new Response(JSON.stringify(runDetail), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    await runsAPI.update('a/b?c', { status: 'completed' });

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/runs/a%2Fb%3Fc',
      expect.any(Object)
    );
  });

  it('rejects an empty body before reaching the network', async () => {
    await expect(runsAPI.update(runAId, {})).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('rejects a body whose only key is explicitly undefined', async () => {
    await expect(runsAPI.update(runAId, { name: undefined })).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('measures the name the server will see, not the one that was typed', async () => {
    mockFetch.mockResolvedValueOnce(
      new Response(JSON.stringify(runDetail), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    await runsAPI.update(runAId, { name: `${'a'.repeat(255)}   ` });

    expect(mockFetch).toHaveBeenCalledWith(
      expect.any(String),
      expect.objectContaining({ body: JSON.stringify({ name: 'a'.repeat(255) }) })
    );
  });

  it('rejects a name the server would refuse as too long', async () => {
    await expect(runsAPI.update(runAId, { name: 'a'.repeat(256) })).rejects.toThrow(
      ValidationError
    );
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('rejects a blank rename before reaching the network', async () => {
    await expect(runsAPI.update(runAId, { name: '   ' })).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('rejects a status the PATCH route does not accept', async () => {
    await expect(
      runsAPI.update(runAId, { status: 'archived' } as unknown as { status: 'completed' })
    ).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('rejects an unknown field the server would 422', async () => {
    await expect(
      runsAPI.update(runAId, { nickname: 'x' } as unknown as { name: string })
    ).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });
});

describe('runsAPI.get', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it.each(['archived', 'draft'])('parses a run whose status is %s', async (status) => {
    mockFetch.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: runAId,
          name: 'Run A',
          status,
          catalog_fingerprint: 'a'.repeat(64),
          data_revision: '7',
          origin_ts_utc: null,
          origin_kind: null,
          created_at: '2026-08-01T00:00:00Z',
          updated_at: '2026-08-01T00:00:00Z',
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      )
    );

    await expect(runsAPI.get(runAId)).resolves.toMatchObject({ status });
  });

  it('exposes the wire `metadata` bag as run_metadata', async () => {
    mockFetch.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: runAId,
          name: 'Run A',
          status: 'completed',
          catalog_fingerprint: 'a'.repeat(64),
          data_revision: '7',
          origin_ts_utc: null,
          origin_kind: null,
          created_at: '2026-08-01T00:00:00Z',
          updated_at: '2026-08-01T00:00:00Z',
          metadata: { site: 'Singapore MSAT', scale_l: 2.0 },
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } }
      )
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

  it('deletes the run route and tolerates the empty 204 body', async () => {
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 204 }));

    await expect(runsAPI.archive(runAId)).resolves.toBeNull();

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/runs/${runAId}`,
      expect.objectContaining({ method: 'DELETE' })
    );
  });

  it('encodes the run id into the path', async () => {
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 204 }));

    await runsAPI.archive('a/b?c');

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/runs/a%2Fb%3Fc',
      expect.any(Object)
    );
  });
});
