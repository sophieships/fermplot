// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { uploadAPI } from '../upload';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});

const experimentId = 'ffffffff-1111-4222-8333-444444444444';
const unitId = 'dddddddd-1111-4222-8333-444444444444';
const etag = `"experiment:${experimentId}:2"`;
const accepted = {
  receipt_id: 'bbbbbbbb-1111-4222-8333-444444444444',
  result_kind: 'ingestion_job',
  job_id: 'cccccccc-1111-4222-8333-444444444444',
  destination: { experiment_id: experimentId, unit_id: unitId },
  expected_record_revision: '2',
  expected_context_revision: '2',
};

describe('uploadAPI.toDestination', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => mockFetch.mockReset());

  it('posts the multipart body without a preset Content-Type and with the command headers', async () => {
    mockFetch.mockResolvedValueOnce(
      new Response(JSON.stringify(accepted), {
        status: 202,
        headers: { 'Content-Type': 'application/json' },
      })
    );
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
    expect(result).toEqual(accepted);
  });
});
