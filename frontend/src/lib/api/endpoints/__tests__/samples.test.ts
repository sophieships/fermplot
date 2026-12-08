// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { jsonResponse } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import {
  FIXTURE_ACQUISITION_ID,
  fixtureDescriptor,
  fixtureOrigin,
} from '@/lib/validation/__tests__/series-fixtures';
import { ValidationError } from '../../errors';
import {
  type AssayResultRead,
  assayResultsAPI,
  type SampleRead,
  type SampleReceipt,
  samplesAPI,
} from '../samples';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const SAMPLE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';
const METRIC_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';
const RESULT_ID = 'dddddddd-dddd-dddd-dddd-dddddddddddd';

function uuid(index: number): string {
  return `00000000-0000-4000-8000-${index.toString().padStart(12, '0')}`;
}

const sampleRead: SampleRead = {
  id: SAMPLE_ID,
  run_id: RUN_ID,
  data_source_id: null,
  sample_code: 'S-001',
  withdrawal_kind: 'analytical_sample',
  kind_origin: { kind: 'default_rule', rule_id: 'withdrawal_kind_default', version: 1 },
  sample_name: null,
  sample_time_hours: 24,
  sample_ts_utc: null,
  sample_ts_raw: null,
  timezone: null,
  time_source: 'manual',
  source_type: 'manual',
  run_event_id: null,
  phase_label: null,
  volume_ml: null,
  metadata: null,
  created_at: '2026-06-01T00:00:00Z',
  updated_at: '2026-06-01T00:00:00Z',
};

const assayResultRead: AssayResultRead = {
  aliquot: null,
  injection: null,
  repeat_ordinal: null,
  acquisition_id: FIXTURE_ACQUISITION_ID,
  acquisition_source_segment_id: null,
  observation_origin: fixtureOrigin(),
  descriptor: fixtureDescriptor(RUN_ID, { unit_symbol: 'g/L' }),
  id: RESULT_ID,
  sample_id: SAMPLE_ID,
  run_id: RUN_ID,
  data_source_id: null,
  measurement_type_id: METRIC_ID,
  metric_code: 'glucose',
  metric_display_name: 'Glucose',
  canonical_status: 'canonical_unit_missing',
  measurement_type_version: null,
  unit_id: null,
  unit_symbol: 'g/L',
  canonical_unit_id: null,
  canonical_unit_symbol: null,
  canonical_value_numeric: null,
  censoring: null,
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

    expect(requestUrl(mockFetch.mock.lastCall![0]).path).toBe(`/api/runs/${RUN_ID}/assay-results`);
    expect(result.assay_results[0].metric_code).toBe('glucose');
  });

  it('rejects an offsetless assay timestamp with the field path', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        assay_results: [{ ...assayResultRead, created_at: '2025-02-19T20:00:00' }],
        total: 1,
        limit: 100,
        offset: 0,
        has_more: false,
        next_cursor: null,
      })
    );

    const read = assayResultsAPI.listRun(RUN_ID);
    await expect(read).rejects.toBeInstanceOf(ValidationError);
    await expect(read).rejects.toMatchObject({
      message: 'Response validation failed',
      errors: { issues: [{ path: ['assay_results', 0, 'created_at'] }] },
    });
  });

  it('declares a sample kind at the run data revision', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse(commandReceipt('sample.create', 'sample', SAMPLE_ID) satisfies SampleReceipt)
    );

    const answered = await samplesAPI.create(
      RUN_ID,
      { sample_code: 'S-001', sample_time_hours: 24, withdrawal_kind: 'partial_harvest' },
      'sample-key',
      '0'
    );

    const [url, init] = mockFetch.mock.calls[0];
    expect(url).toBe('http://localhost:3100/api/runs/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa/samples');
    expect(new Headers(init.headers).get('Idempotency-Key')).toBe('sample-key');
    expect(new Headers(init.headers).get('If-Match')).toBe(`"run:${RUN_ID}:0"`);
    expect(answered.result).toEqual({ kind: 'sample', id: SAMPLE_ID, data_revision: '1' });
    const body = JSON.parse(init.body as string);
    expect(body).toMatchObject({
      sample_code: 'S-001',
      sample_time_hours: 24,
      withdrawal_kind: 'partial_harvest',
      time_source: 'manual',
      source_type: 'manual',
    });
  });

  it('posts an assay-result create payload to the sample route', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse(
        commandReceipt('assay_result.create', 'assay_result', RESULT_ID) satisfies SampleReceipt
      )
    );

    const answered = await assayResultsAPI.create(
      SAMPLE_ID,
      {
        measurement_type_code: 'glucose',
        unit_symbol: 'g/L',
        value_numeric: 4.2,
      },
      'assay-key'
    );

    const [url, init] = mockFetch.mock.calls[0];
    expect(url).toBe(
      'http://localhost:3100/api/samples/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb/assay-results'
    );
    expect(new Headers(init.headers).get('Idempotency-Key')).toBe('assay-key');
    expect(answered.result.id).toBe(RESULT_ID);
    const body = JSON.parse(init.body as string);
    expect(body).toMatchObject({
      measurement_type_code: 'glucose',
      unit_symbol: 'g/L',
      value_numeric: 4.2,
      quality: 'good',
    });
  });

  it('rejects a noncanonical assay receipt revision', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse(commandReceipt('assay_result.create', 'assay_result', RESULT_ID, '01'))
    );

    await expect(
      assayResultsAPI.create(
        SAMPLE_ID,
        { measurement_type_code: 'glucose', unit_symbol: 'g/L', value_numeric: 4.2 },
        'assay-key'
      )
    ).rejects.toMatchObject({
      name: 'ValidationError',
      errors: { issues: [{ path: ['result', 'data_revision'] }] },
    });
  });

  it('validates create payloads before sending them', async () => {
    await expect(
      assayResultsAPI.create(
        SAMPLE_ID,
        {
          measurement_type_code: 'glucose',
          unit_symbol: 'g/L',
          value_numeric: 4.2,
          value_text: 'also',
        },
        'assay-key'
      )
    ).rejects.toThrow(ValidationError);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('validates sample create payloads before sending them', async () => {
    await expect(samplesAPI.create(RUN_ID, { sample_code: 'S-001' }, 'sample-key')).rejects.toThrow(
      ValidationError
    );
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it('requires a UTC offset on a sample create timestamp', async () => {
    await expect(
      samplesAPI.create(
        RUN_ID,
        { sample_code: 'S-001', sample_ts_utc: '2026-03-08T04:00:00' },
        'sample-key'
      )
    ).rejects.toMatchObject({ errors: { issues: [{ path: ['sample_ts_utc'] }] } });
    expect(mockFetch).not.toHaveBeenCalled();

    mockFetch.mockResolvedValueOnce(
      jsonResponse(commandReceipt('sample.create', 'sample', SAMPLE_ID))
    );
    await samplesAPI.create(
      RUN_ID,
      { sample_code: 'S-001', sample_ts_utc: '2026-03-08T04:00:00-08:00' },
      'sample-key'
    );
    expect(JSON.parse(mockFetch.mock.calls[0][1].body as string)).toMatchObject({
      sample_ts_utc: '2026-03-08T04:00:00-08:00',
    });
  });

  it('builds query params into the assay-results URL', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ assay_results: [], total: 0, limit: 500, offset: 0, has_more: false })
    );

    await assayResultsAPI.listRun(RUN_ID, { limit: 500, metric_code: 'glucose' });

    const [url] = mockFetch.mock.calls[0];
    expect(requestUrl(url).params).toMatchObject({ limit: '500', metric_code: 'glucose' });
  });

  it('lists all samples sequentially with server-provided cursors', async () => {
    mockFetch
      .mockResolvedValueOnce(
        jsonResponse({
          samples: [sampleRead],
          total: 2,
          limit: 500,
          offset: 0,
          has_more: true,
          next_cursor: SAMPLE_ID,
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          samples: [{ ...sampleRead, id: uuid(2), sample_code: 'S-002' }],
          total: 2,
          limit: 500,
          offset: 0,
          has_more: false,
          next_cursor: null,
        })
      );

    const result = await samplesAPI.listAllRun(RUN_ID, { limit: 1, offset: 40 });

    expect(result.items.map(({ sample_code }) => sample_code)).toEqual(['S-001', 'S-002']);
    expect(result.total).toBe(2);
    expect(result.truncated).toBe(false);
    expect(mockFetch.mock.calls.map(([url]) => requestUrl(url).params)).toEqual([
      expect.objectContaining({ limit: '500', offset: '0', cursor: 'true' }),
      expect.objectContaining({ after_id: SAMPLE_ID }),
    ]);
  });

  it('preserves assay filters while overriding list-all pagination', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ assay_results: [], total: 0, limit: 500, offset: 0, has_more: false })
    );

    await assayResultsAPI.listAllRun(RUN_ID, {
      sample_id: SAMPLE_ID,
      metric_code: 'glucose',
      quality: 'suspect',
      limit: 12,
      offset: 99,
    });

    const [url] = mockFetch.mock.calls[0];
    expect(requestUrl(url).params).toMatchObject({
      sample_id: SAMPLE_ID,
      metric_code: 'glucose',
      quality: 'suspect',
      limit: '500',
      offset: '0',
    });
  });

  it('deduplicates assay results while advancing by server cursors', async () => {
    mockFetch
      .mockResolvedValueOnce(
        jsonResponse({
          assay_results: [assayResultRead, { ...assayResultRead, id: uuid(2) }],
          total: 3,
          limit: 500,
          offset: 10,
          has_more: true,
          next_cursor: uuid(2),
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          assay_results: [assayResultRead, { ...assayResultRead, id: uuid(3) }],
          total: 3,
          limit: 500,
          offset: 12,
          has_more: false,
          next_cursor: null,
        })
      );

    const result = await assayResultsAPI.listAllRun(RUN_ID);

    expect(result.items.map((item) => item.id)).toEqual([RESULT_ID, uuid(2), uuid(3)]);
    expect(String(mockFetch.mock.calls[1][0])).toContain(`after_id=${uuid(2)}`);
  });

  it('marks a deduplicated pagination gap as truncated', async () => {
    mockFetch
      .mockResolvedValueOnce(
        jsonResponse({
          assay_results: [assayResultRead, { ...assayResultRead, id: uuid(2) }],
          total: 4,
          limit: 500,
          offset: 0,
          has_more: true,
          next_cursor: uuid(2),
        })
      )
      .mockResolvedValueOnce(
        jsonResponse({
          assay_results: [assayResultRead, { ...assayResultRead, id: uuid(3) }],
          total: 4,
          limit: 500,
          offset: 2,
          has_more: false,
          next_cursor: null,
        })
      );

    const result = await assayResultsAPI.listAllRun(RUN_ID);

    expect(result.items.map((item) => item.id)).toEqual([RESULT_ID, uuid(2), uuid(3)]);
    expect(result.total).toBe(4);
    expect(result.truncated).toBe(true);
  });

  it('fails explicitly when a sample page claims more items but is empty', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ samples: [], total: 1, limit: 500, offset: 0, has_more: true })
    );

    await expect(samplesAPI.listAllRun(RUN_ID)).rejects.toThrow(
      'Paginated assay request stalled on an empty page'
    );
  });

  it('marks assay results truncated at the ten-page ceiling', async () => {
    for (let page = 0; page < 10; page += 1) {
      mockFetch.mockResolvedValueOnce(
        jsonResponse({
          assay_results: [{ ...assayResultRead, id: uuid(page + 1) }],
          total: 11,
          limit: 500,
          offset: page,
          has_more: true,
          next_cursor: uuid(page + 1),
        })
      );
    }

    const result = await assayResultsAPI.listAllRun(RUN_ID);

    expect(result.items).toHaveLength(10);
    expect(result.total).toBe(11);
    expect(result.truncated).toBe(true);
    expect(mockFetch).toHaveBeenCalledTimes(10);
    expect(String(mockFetch.mock.calls[9][0])).toContain(`after_id=${uuid(9)}`);
  });
});
