// @vitest-environment happy-dom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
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
});
