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

  it.each([
    {
      shape: 'list',
      body: { metrics: [metricListItem], total: 1 },
      request: () => metricsAPI.list({ include_unreviewed: true }),
      url: 'http://localhost:3100/api/metrics?include_unreviewed=true',
      expected: { metrics: [{ display_name: 'Glucose Concentration' }] },
    },
    {
      shape: 'detail',
      body: metricDetail,
      request: () => metricsAPI.get('glucose_conc'),
      url: 'http://localhost:3100/api/metrics/glucose_conc',
      expected: { display_name: 'Glucose Concentration', validation_min: 0 },
    },
  ])('validates $shape responses with display_name fields', async ({
    body,
    request,
    url,
    expected,
  }) => {
    mockFetch.mockResolvedValueOnce(
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );

    await expect(request()).resolves.toMatchObject(expected);

    expect(mockFetch).toHaveBeenCalledWith(url, expect.objectContaining({ method: 'GET' }));
  });
});
