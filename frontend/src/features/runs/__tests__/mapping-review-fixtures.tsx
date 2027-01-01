import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { type ApiFetchStub, type RecordedRequest, stubApiFetch } from '@/__tests__/fetch-stub';
import { metricMapping, renderWithProviders } from '@/__tests__/test-utils';
import { MappingReviewPanel } from '@/features/runs/components/mapping-review-panel';
import { useMappingReprocess } from '@/features/runs/hooks/use-mapping-reprocess';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { ingestionJob } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { IngestionAcceptedResponse } from '@/lib/api/endpoints/ingestions';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import type { Metric } from '@/lib/api/endpoints/metrics';

export const MAPPINGS = '/api/runs/{run_id}/metric-mappings';
export const MAPPING = '/api/metric-mappings/{mapping_id}';
export const JOB = '/api/ingestions/{job_id}';
export const REPROCESS = '/api/ingestions/{data_source_id}/reprocess';
export const GRAMS_PER_LITRE = '22222222-2222-2222-2222-222222222222';
export const MILLIGRAMS_PER_LITRE = '33333333-3333-3333-3333-333333333333';

const unit = (
  id: string,
  symbol: string,
  name: string,
  unit_type: string,
  base_unit_id: string | null = null
) => unitFixture({ id, symbol, name, unit_type, base_unit_id });

const units = [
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
  serveMappingReview(api, ...mappings);
  return api;
}

export function serveMappingReview(api: ApiFetchStub, ...mappings: MetricMapping[]) {
  api.on('get', '/api/runs/{run_id}/ingestions', { run_id: metricMapping.run_id, jobs: [] });
  api.on('get', JOB, ({ pathParams }) => ingestionJob({ ...reprocessJob, id: pathParams.job_id }));
  api.on('get', MAPPINGS, mappingPage(mappings));
  api.on('get', '/api/units', units);
  serveMetrics(api, [od600, glucose]);
}

function Review() {
  const review = useMappingReprocess(metricMapping.run_id, () => {});
  return (
    <>
      {review.monitors}
      <MappingReviewPanel runId={metricMapping.run_id} review={review} />
    </>
  );
}

export function renderMappings(role: 'viewer' | 'technician' = 'technician') {
  return renderWithProviders(<Review />, {
    auth: { role },
  });
}

export const glucoseMapping: MetricMapping = {
  ...metricMapping,
  original_column: 'GLC',
  current_metric: { ...metricMapping.current_metric, code: 'glucose', display_name: 'Glucose' },
  unit: null,
  unit_resolution: 'absent',
  unit_symbol_raw: null,
};

export const confirmedGlucose: MetricMapping = {
  ...glucoseMapping,
  unit: {
    id: MILLIGRAMS_PER_LITRE,
    symbol: 'mg/L',
    name: 'milligrams per liter',
    unit_type: 'concentration',
  },
  unit_resolution: 'resolved',
  resolution_method: 'manual',
  is_confirmed: true,
};

export const reprocessJob: IngestionAcceptedResponse = {
  id: 'job-1',
  data_source_id: metricMapping.data_source_id,
  run_id: metricMapping.run_id,
  status: 'pending',
  current_step: null,
  completed_at: null,
  created_at: '2026-10-28T00:00:00Z',
};

export const keyOf = ({ headers }: RecordedRequest) => headers.get('Idempotency-Key');

export const unitPicker = (column = 'GLC') =>
  screen.findByRole('combobox', { name: `Unit for ${column}` });

export async function chooseUnit(name: RegExp, column?: string) {
  await userEvent.click(await unitPicker(column));
  await userEvent.click(await screen.findByRole('option', { name }));
}

export async function giveReason() {
  const dialog = within(await screen.findByRole('dialog', { name: 'Reprocess source' }));
  await userEvent.click(dialog.getByRole('radio', { name: 'Recalibration' }));
  await userEvent.click(dialog.getByRole('button', { name: 'Reprocess' }));
}
