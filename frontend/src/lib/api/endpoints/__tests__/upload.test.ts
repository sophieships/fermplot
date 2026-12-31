import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import type { components } from '../../generated/openapi';
import { inferFileKind } from '../infer-file-kind';
import { uploadAPI } from '../upload';

global.fetch = vi.fn();

const experimentId = 'ffffffff-1111-4222-8333-444444444444';
const unitId = 'dddddddd-1111-4222-8333-444444444444';
const etag = `"experiment:${experimentId}:2"`;
const accepted: components['schemas']['UploadDestinationAccepted'] = {
  receipt_id: 'bbbbbbbb-1111-4222-8333-444444444444',
  result_kind: 'ingestion_job',
  job_id: 'cccccccc-1111-4222-8333-444444444444',
  destination: { experiment_id: experimentId, unit_id: unitId },
  expected_record_revision: '2',
  expected_context_revision: '2',
};

it('sends only the file header sample and returns the inferred kind with added fields', async () => {
  const mockFetch = vi.mocked(global.fetch);
  mockFetch.mockReset();
  mockFetch.mockResolvedValueOnce(
    jsonResponse({ file_kind: 'assay', service_note: 'matched the header' })
  );
  const header = 'time,sample\n';
  const file = new File([header, 'x'.repeat(70000)], 'results.csv', { type: 'text/csv' });

  const inference = await inferFileKind(file);

  const [url, request] = mockFetch.mock.lastCall ?? [];
  expect(url).toBe('http://localhost:3100/api/upload/file-kind');
  expect(request?.method).toBe('POST');
  expect(new Headers(request?.headers).has('Content-Type')).toBe(false);
  const body = request?.body;
  const sample = body instanceof FormData && body.get('file');
  expect(sample).toBeInstanceOf(File);
  if (!(sample instanceof File)) throw new Error('Missing header sample');
  expect(sample.name).toBe('header.csv');
  expect(await sample.text()).toBe(header + 'x'.repeat(65524));
  expect(inference).toMatchObject({ file_kind: 'assay', service_note: 'matched the header' });
});

it('includes a late controller reset in the bounded timestamp sample', async () => {
  const mockFetch = vi.mocked(global.fetch);
  mockFetch.mockReset();
  mockFetch.mockResolvedValueOnce(jsonResponse({ file_kind: null }));
  const file = new File(
    ['Timestamp,pH\n', '2025-02-01T00:01:00Z,7\n'.repeat(8000), '2000-01-01T00:01:10Z,7.3\n'],
    'controller.csv'
  );
  await inferFileKind(file);
  const body = mockFetch.mock.lastCall?.[1]?.body;
  const sample = body instanceof FormData && body.get('file');
  if (!(sample instanceof File)) throw new Error('Missing controller sample');
  expect(sample.size).toBeLessThanOrEqual(65536);
  expect(await sample.text()).toMatch(/^Timestamp,pH\n[\s\S]*\n2000-01-01T00:01:10Z,7.3\n$/);
});

describe('uploadAPI.toDestination', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => mockFetch.mockReset());

  it('posts the multipart body without a preset Content-Type and with the command headers', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(accepted, { status: 202 }));
    const formData = new FormData();
    formData.append('file', new File(['t,v\n0,1\n'], 'run.csv', { type: 'text/csv' }));
    formData.append('timezone', 'UTC');
    formData.append('file_kind', 'timeseries');
    formData.append(
      'destination',
      JSON.stringify({ experiment_id: experimentId, unit_id: unitId })
    );

    const result = await uploadAPI.toDestination(formData, 'ui-key', etag);

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/upload',
      expect.objectContaining({ method: 'POST', body: formData })
    );
    const headers = new Headers((mockFetch.mock.calls[0][1] as RequestInit).headers);
    expect(headers.has('Content-Type')).toBe(false);
    expect(headers.get('Idempotency-Key')).toBe('ui-key');
    expect(headers.get('If-Match')).toBe(etag);
    expect(result).toEqual({
      receipt_id: 'bbbbbbbb-1111-4222-8333-444444444444',
      result_kind: 'ingestion_job',
      job_id: 'cccccccc-1111-4222-8333-444444444444',
      destination: {
        experiment_id: 'ffffffff-1111-4222-8333-444444444444',
        unit_id: 'dddddddd-1111-4222-8333-444444444444',
      },
      expected_record_revision: '2',
      expected_context_revision: '2',
    });
  });
});

describe('uploadAPI.plain', () => {
  const mockFetch = vi.mocked(global.fetch);
  const completed: components['schemas']['FileUploadResponse'] = {
    file_id: null,
    job_id: null,
    data_source_id: 'source-1',
    run_id: 'run-1',
    data_revision: '4',
    filename: 'test.csv',
    status: 'completed',
    rows_processed: 100,
    columns_detected: ['Time (h)', 'OD 600'],
    time_ranges: { 'OD 600': [0], temperature: [0, 24] },
    resolution_status: null,
    skipped_measurements: [],
    warnings: [],
    is_duplicate: true,
    source_profile: null,
    interpretation: {
      kind: 'timeseries',
      timezone: 'UTC',
      timestamp_policy: 'ambr_naive_iso8601_100ns_v1',
      parser_version: 'ambr250_pegasus003_v1',
      options: '{"adapter_version":"ambr250_pegasus003_v1","channels":["pH (pH)"]}',
      fingerprint: 'a'.repeat(64),
    },
  };

  beforeEach(() => mockFetch.mockReset());

  it('reads a completed duplicate with null identifiers and the station options', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(completed));
    const data = new FormData();
    data.set('staged_file_id', 'staged-1');

    const result = await uploadAPI.plain(data, 'replay');

    expect(result).toMatchObject({
      file_id: null,
      job_id: null,
      data_revision: '4',
      is_duplicate: true,
      time_ranges: { 'OD 600': [0], temperature: [0, 24] },
      resolution_status: null,
      interpretation: {
        options: '{"adapter_version":"ambr250_pegasus003_v1","channels":["pH (pH)"]}',
      },
    });
  });

  it('sets the duplicate and unresolved defaults when the server omits them', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
        ...completed,
        is_duplicate: undefined,
        resolution_status: {
          resolved: ['OD 600'],
          ambiguous: {},
        },
      })
    );

    const result = await uploadAPI.plain(new FormData(), 'defaults');

    expect(result).toMatchObject({
      rows_processed: 100,
      is_duplicate: false,
      resolution_status: { unresolved: [] },
    });
  });

  it('resends the same multipart payload and key when the transport retries a failure', async () => {
    mockFetch
      .mockResolvedValueOnce(jsonResponse({ detail: 'Unavailable' }, { status: 503 }))
      .mockResolvedValueOnce(jsonResponse(completed));
    const formData = new FormData();
    formData.set('file', new File(['t,v\n0,1\n'], 'run.csv', { type: 'text/csv' }));

    await uploadAPI.plain(formData, 'plain-replay', {
      retry: { times: 2, delay: 0 },
      workspaceId: 'workspace-a',
    });

    expect(mockFetch).toHaveBeenCalledTimes(2);
    for (const [url, request] of mockFetch.mock.calls) {
      expect(url).toBe('http://localhost:3100/api/upload');
      const headers = new Headers(request?.headers);
      expect(headers.get('X-Workspace-ID')).toBe('workspace-a');
      expect(headers.get('Idempotency-Key')).toBe('plain-replay');
      expect(headers.has('Content-Type')).toBe(false);
      const body = request?.body;
      expect(body).toBeInstanceOf(FormData);
      const part = body instanceof FormData && body.get('file');
      expect(part instanceof File && part.name).toBe('run.csv');
    }
  });
});
