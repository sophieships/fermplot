import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
// @vitest-environment happy-dom
import { requestUrl } from '@/__tests__/request-url';
import { ValidationError } from '../../errors';
import { experimentsAPI } from '../experiments';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});

const experimentId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';

const experiment = {
  id: experimentId,
  objective: null,
  experiment_type: 'unknown',
  program: null,
  legacy_status: null,
  owner_membership_id: null,
  predecessor_id: null,
  record_revision: '0',
  context_revision: '0',
  planned_unit_count: 0,
  bound_unit_count: 0,
  started_at: null,
  completed_at: null,
  archived_at: null,
  archived_from_status: null,
  owner: null,
  predecessor: null,
  name: 'DOE-1',
  description: 'Two-factor screen',
  status: 'active',
  editable: true,
  run_count: 3,
  created_at: '2026-08-01T00:00:00Z',
  updated_at: '2026-08-02T00:00:00Z',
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

  it('omits untouched metadata, sends edited values, and sends null to clear a field', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({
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
      })
    );

    await experimentsAPI.update(
      experimentId,
      { name: 'Glucose screen', description: null },
      'metadata-edit',
      '0'
    );

    const [, request] = mockFetch.mock.lastCall!;
    expect(request.method).toBe('PATCH');
    expect(JSON.parse(request.body)).toEqual({ name: 'Glucose screen', description: null });
  });

  it('rejects a response with no run count', async () => {
    const withoutRunCount: Record<string, unknown> = { ...experiment };
    delete withoutRunCount.run_count;
    mockFetch.mockResolvedValueOnce(jsonResponse(withoutRunCount));

    await expect(experimentsAPI.get(experimentId)).rejects.toThrow(ValidationError);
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
