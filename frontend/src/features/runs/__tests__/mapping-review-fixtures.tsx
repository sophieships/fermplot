import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { metricMapping, renderWithProviders } from '@/__tests__/test-utils';
import { MappingReviewPanel } from '@/features/runs/components/mapping-review-panel';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import type { Metric } from '@/lib/api/endpoints/metrics';

export const MAPPINGS = '/api/runs/{run_id}/metric-mappings';
export const MAPPING = '/api/metric-mappings/{mapping_id}';
export const GRAMS_PER_LITRE = '22222222-2222-2222-2222-222222222222';
export const MILLIGRAMS_PER_LITRE = '33333333-3333-3333-3333-333333333333';

const unit = (
  id: string,
  symbol: string,
  name: string,
  unit_type: string,
  base_unit_id: string | null = null
) => unitFixture({ id, symbol, name, unit_type, base_unit_id });

export const units = [
  unit(GRAMS_PER_LITRE, 'g/L', 'grams per liter', 'concentration'),
  unit(MILLIGRAMS_PER_LITRE, 'mg/L', 'milligrams per liter', 'concentration', GRAMS_PER_LITRE),
  unit('44444444-4444-4444-4444-444444444444', 'mM', 'millimolar', 'concentration'),
  unit('55555555-5555-5555-5555-555555555555', '%', 'percent', 'dimensionless'),
  unit('66666666-6666-6666-6666-666666666666', 'pH', 'pH', 'acidity'),
];

const od600 = metricFixture('od_600', 'OD 600', { id: metricMapping.current_metric.id });
export const glucose = metricFixture('glucose', 'Glucose', { default_unit_id: GRAMS_PER_LITRE });

export function mappingPage(mappings: MetricMapping[], offset = 0, limit = 100) {
  const page = mappings.slice(offset, offset + limit);
  const { length: total } = mappings;
  return { mappings: page, total, limit, offset, has_more: offset + page.length < total };
}

export function serveMetrics(api: ApiFetchStub, metrics: Metric[]) {
  const page = { total: metrics.length, limit: 50, offset: 0 };
  api.on('get', '/api/metrics', { ...page, metrics });
  for (const metric of metrics)
    api.on('get', `/api/metrics/${metric.code}` as '/api/metrics/{code}', metric);
}

export function serveMappings(...mappings: MetricMapping[]): ApiFetchStub {
  const api = stubApiFetch();
  api.on('get', MAPPINGS, mappingPage(mappings));
  api.on('get', '/api/units', units);
  serveMetrics(api, [od600, glucose]);
  return api;
}

export function renderMappings(role: 'viewer' | 'technician' = 'technician') {
  return renderWithProviders(<MappingReviewPanel runId={metricMapping.run_id} />, {
    auth: { role },
  });
}
