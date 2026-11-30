// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import type { components } from '../../generated/openapi';
import type { MetricListItem } from '../metrics';
import { metricsAPI } from '../metrics';
import { metricFixture } from './catalogue-fixtures';

global.fetch = vi.fn();

Object.defineProperty(window, 'location', {
  value: {
    origin: 'http://localhost:3100',
  },
  writable: true,
});

const metricId = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const metricDetail = metricFixture('glucose_conc', 'Glucose Concentration', {
  id: metricId,
  measurement_category: 'offline_assay',
  is_timeseries: false,
  validation_min: 0,
  validation_max: 100,
});
const metricListItem: MetricListItem = metricDetail;

describe('metricsAPI', () => {
  const mockFetch = global.fetch as ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockFetch.mockReset();
  });

  it('normalizes the legacy items envelope', async () => {
    mockFetch.mockResolvedValueOnce(jsonResponse({ items: [metricListItem], total: 17 }));

    const result = await metricsAPI.list();
    expect(result.total).toBe(17);
    expect(result.metrics.map(({ code }) => code)).toEqual(['glucose_conc']);
  });

  it('preserves metric refusal codes and messages', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse(
        { detail: { code: 'metric_not_found', message: 'Metric not found' } },
        { status: 404, statusText: 'Not Found' }
      )
    );

    await expect(metricsAPI.get('missing')).rejects.toMatchObject({
      name: 'APIError',
      status: 404,
      message: 'API Error: 404 Not Found',
      body: { detail: { code: 'metric_not_found', message: 'Metric not found' } },
    });
  });

  it.each([
    {
      shape: 'list',
      body: {
        metrics: [metricListItem],
        total: 1,
        limit: 25,
        offset: 0,
      } satisfies components['schemas']['MetricListResponse'],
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
  ])(
    'reads $shape responses with display_name fields',
    async ({ body, request, url, expected }) => {
      mockFetch.mockResolvedValueOnce(jsonResponse(body));

      await expect(request()).resolves.toMatchObject(expected);

      expect(mockFetch).toHaveBeenCalledWith(url, expect.objectContaining({ method: 'GET' }));
    }
  );
});
