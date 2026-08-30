// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { metricsAPI } from '../metrics';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3100',
  },
  writable: true,
});

const metricId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const metricListItem = {
  id: metricId,
  code: 'glucose_conc',
  display_name: 'Glucose Concentration',
  measurement_category: 'offline_assay',
  default_unit_id: null,
  is_timeseries: false,
  is_active: true,
  is_reviewed: true,
  updated_at: '2026-05-01T00:00:00Z',
};

const metricDetail = {
  ...metricListItem,
  description: null,
  molar_mass: null,
  alternative_names: [],
  sub_metrics: [],
  validation_min: 0,
  validation_max: 100,
  created_at: '2026-05-01T00:00:00Z',
};

describe('metricsAPI', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('validates list responses with display_name fields', async () => {
    mockFetch.mockResolvedValueOnce(
      new Response(JSON.stringify({ metrics: [metricListItem], total: 1 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    const result = await metricsAPI.list({ include_unreviewed: true });

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/metrics?include_unreviewed=true',
      expect.objectContaining({ method: 'GET' })
    );
    expect(result.metrics[0].display_name).toBe('Glucose Concentration');
  });

  it('validates detail responses with display_name fields', async () => {
    mockFetch.mockResolvedValueOnce(
      new Response(JSON.stringify(metricDetail), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    const result = await metricsAPI.get('glucose_conc');

    expect(mockFetch).toHaveBeenCalledWith(
      'http://localhost:3100/api/metrics/glucose_conc',
      expect.objectContaining({ method: 'GET' })
    );
    expect(result.display_name).toBe('Glucose Concentration');
    expect(result.validation_min).toBe(0);
  });
});
