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
  request: {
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
  runs: [
    {
      id: runAId,
      name: 'Run A',
      status: 'completed',
      created_at: '2026-05-01T00:00:00Z',
    },
    {
      id: runBId,
      name: 'Run B',
      status: 'completed',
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
      run_id: runAId,
      variable_name: 'OD600',
      variable_display_name: 'OD600',
      unit: 'AU',
      points: [
        {
          time_hours: 0,
          value: 0.5,
          quality: 'good',
        },
      ],
      point_count: 1,
      downsampled: false,
    },
  ],
  missing_series: [],
  warnings: [],
};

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
        body: JSON.stringify({ ...request, compatibility_mode: 'warn' }),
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
