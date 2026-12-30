import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import type { components } from '../../generated/openapi';
import { uploadAPI } from '../upload';

global.fetch = vi.fn();

it('sends only the file header sample and returns the inferred kind with added fields', async () => {
  const mockFetch = vi.mocked(global.fetch);
  mockFetch.mockReset();
  mockFetch.mockResolvedValueOnce(
    jsonResponse({ file_kind: 'assay', service_note: 'matched the header' })
  );
  const header = 'time,sample\n';
  const file = new File([header, 'x'.repeat(70000)], 'results.csv', { type: 'text/csv' });

  const inference = await uploadAPI.inferFileKind(file);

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
