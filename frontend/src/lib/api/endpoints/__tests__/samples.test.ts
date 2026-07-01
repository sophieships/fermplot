import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ValidationError } from '../../errors';
import { assayResultsAPI, samplesAPI } from '../samples';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const SAMPLE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const METRIC_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
const RESULT_ID = 'dddddddd-dddd-dddd-dddd-dddddddddddd';

const sampleRead = {
  id: SAMPLE_ID,
  run_id: RUN_ID,
  data_source_id: null,
  sample_code: 'S-001',
  sample_name: null,
  sample_time_hours: 24,
  sample_ts_utc: null,
  sample_ts_raw: null,
  timezone: null,
  time_source: 'manual',
  source_type: 'manual',
  run_event_id: null,
  phase_label: null,
  metadata: null,
  created_at: '2026-06-01T00:00:00Z',
  updated_at: '2026-06-01T00:00:00Z',
};

const assayResultRead = {
  id: RESULT_ID,
  sample_id: SAMPLE_ID,
  run_id: RUN_ID,
  data_source_id: null,
  measurement_type_id: METRIC_ID,
  metric_code: 'glucose',
  metric_display_name: 'Glucose',
  measurement_type_version: null,
  unit_id: null,
  unit_symbol: 'g/L',
  measurement_id: null,
  value_numeric: 4.2,
  value_text: null,
  value_json: null,
  method: null,
  preparation: null,
  dilution_factor: null,
  quality: 'good',
  validation_flags: null,
  metadata: null,
  created_at: '2026-06-01T00:00:00Z',
  updated_at: '2026-06-01T00:00:00Z',
};

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('samplesAPI / assayResultsAPI', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('lists run assay results from the backend route', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        assay_results: [assayResultRead],
        total: 1,
        limit: 100,
        offset: 0,
        has_more: false,
      })
    );

    const result = await assayResultsAPI.listRun(RUN_ID);

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/runs/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa/assay-results',
      expect.objectContaining({ method: 'GET' })
    );
    expect(result.assay_results[0].metric_code).toBe('glucose');
  });

  it('posts a sample create payload to the run samples route', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(sampleRead));

    await samplesAPI.create(RUN_ID, { sample_code: 'S-001', sample_time_hours: 24 });

    const [url, init] = mockFetch.mock.calls[0];
    expect(url).toBe('http://localhost:3100/api/runs/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa/samples');
    expect(init.method).toBe('POST');
    const body = JSON.parse(init.body as string);
    expect(body).toMatchObject({
      sample_code: 'S-001',
      sample_time_hours: 24,
      time_source: 'manual',
      source_type: 'manual',
    });
  });

  it('posts an assay-result create payload to the sample route', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(assayResultRead));

    await assayResultsAPI.create(SAMPLE_ID, {
      measurement_type_code: 'glucose',
      unit_symbol: 'g/L',
      value_numeric: 4.2,
    });

    const [url, init] = mockFetch.mock.calls[0];
    expect(url).toBe(
      'http://localhost:3100/api/samples/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb/assay-results'
    );
    expect(init.method).toBe('POST');
    const body = JSON.parse(init.body as string);
    expect(body).toMatchObject({
      measurement_type_code: 'glucose',
      unit_symbol: 'g/L',
      value_numeric: 4.2,
      quality: 'good',
    });
  });

  it('validates create payloads before sending them', async () => {
    await expect(
      assayResultsAPI.create(SAMPLE_ID, {
        measurement_type_code: 'glucose',
        unit_symbol: 'g/L',
        value_numeric: 4.2,
        value_text: 'also',
      })
    ).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('validates sample create payloads before sending them', async () => {
    await expect(
      // Missing a time anchor (sample_time_hours / sample_ts_utc).
      samplesAPI.create(RUN_ID, { sample_code: 'S-001' })
    ).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('rejects malformed assay-result responses from the backend', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        assay_results: [{ ...assayResultRead, quality: 'unknown' }],
        total: 1,
        limit: 100,
        offset: 0,
        has_more: false,
      })
    );

    await expect(assayResultsAPI.listRun(RUN_ID)).rejects.toThrow(ValidationError);
  });

  it('builds query params into the assay-results URL', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ assay_results: [], total: 0, limit: 500, offset: 0, has_more: false })
    );

    await assayResultsAPI.listRun(RUN_ID, { limit: 500, metric_code: 'glucose' });

    const [url] = mockFetch.mock.calls[0];
    expect(url).toContain('limit=500');
    expect(url).toContain('metric_code=glucose');
  });
});
