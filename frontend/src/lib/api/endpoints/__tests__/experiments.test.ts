// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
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
  capabilities: { responses: false },
  owner: null,
  predecessor: null,
  name: 'DOE-1',
  description: 'Two-factor screen',
  status: 'active',
  run_count: 3,
  created_at: '2026-08-01T00:00:00Z',
  updated_at: '2026-08-02T00:00:00Z',
};

function jsonResponse(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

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

    const result = await experimentsAPI.list({ status: 'active', limit: 50 });

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/experiments?status=active&limit=50',
      expect.objectContaining({ method: 'GET' })
    );
    expect(result.experiments[0].name).toBe('DOE-1');
    expect(result.experiments[0].run_count).toBe(3);
  });

  it('reads one experiment by id', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse(experiment));

    const result = await experimentsAPI.get(experimentId);

    expect(mockFetch).toHaveBeenCalledWith(
      `http://localhost:3100/api/experiments/${experimentId}`,
      expect.objectContaining({ method: 'GET' })
    );
    expect(result.description).toBe('Two-factor screen');
  });

  it('rejects a response with no run count', async () => {
    const withoutRunCount: Record<string, unknown> = { ...experiment };
    delete withoutRunCount.run_count;
    mockFetch.mockResolvedValueOnce(jsonResponse(withoutRunCount));

    await expect(experimentsAPI.get(experimentId)).rejects.toThrow(ValidationError);
  });

  it('reads the normalized legacy status with its preserved original value', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ ...experiment, status: 'legacy', legacy_status: 'draft' })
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
