import { beforeEach, describe, expect, it, vi } from 'vitest';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { jsonResponse } from '@/__tests__/json-response';
// @vitest-environment happy-dom
import { experimentsAPI } from '../experiments';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: { origin: 'http://localhost:3100' },
  writable: true,
});

const experimentId = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';

const experiment = experimentFixture({
  id: experimentId,
  name: 'DOE-1',
  description: 'Two-factor screen',
  status: 'active',
  run_count: 3,
});

describe('experimentsAPI', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('rejects a detail timestamp without an offset and names the field', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ ...experiment, started_at: '2026-09-05T00:15:00' })
    );

    await expect(experimentsAPI.get(experimentId)).rejects.toMatchObject({
      name: 'ValidationError',
      errors: { issues: [expect.objectContaining({ path: ['started_at'] })] },
    });
  });
});
