import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render as renderElement, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { expect, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';
import { unitsAPI } from '@/lib/api/endpoints/units';

export const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
export const SAMPLE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

const GRAMS_PER_LITRE_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

export const unitsResponse = [
  unitFixture({
    id: GRAMS_PER_LITRE_ID,
    symbol: 'g/L',
    name: 'Grams per litre',
    unit_type: 'concentration',
    base_unit_id: null,
  }),
  unitFixture({
    id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
    symbol: '%',
    name: 'Percent',
    unit_type: 'ratio',
    base_unit_id: null,
  }),
  unitFixture({
    id: 'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee',
    symbol: '1',
    name: 'Dimensionless',
    unit_type: 'dimensionless',
    base_unit_id: null,
  }),
];

export function render(element: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return renderElement(<QueryClientProvider client={client}>{element}</QueryClientProvider>);
}

const metricsResponse = {
  total: 3,
  metrics: [
    metricFixture('glucose', 'Glucose', {
      id: 'm1',
      measurement_category: 'offline_assay',
      default_unit_id: GRAMS_PER_LITRE_ID,
      is_timeseries: false,
      is_active: true,
      is_reviewed: true,
      updated_at: '2026-06-01T00:00:00Z',
    }),
    metricFixture('do_percent', 'Dissolved Oxygen', {
      id: 'm2',
      measurement_category: 'process_variable',
      default_unit_id: null,
      is_timeseries: true,
      is_active: true,
      is_reviewed: true,
      updated_at: '2026-06-01T00:00:00Z',
    }),
    metricFixture('legacy_assay', 'Legacy Assay', {
      id: 'm3',
      measurement_category: 'offline_assay',
      default_unit_id: null,
      is_timeseries: false,
      is_active: false,
      is_reviewed: true,
      updated_at: '2026-06-01T00:00:00Z',
    }),
  ],
};

export async function openAnalytes(): Promise<void> {
  await userEvent.click(screen.getByLabelText('Analyte'));
  await screen.findByRole('option', { name: /^Glucose/ });
}

export async function chooseAnalyte(name: string): Promise<void> {
  await userEvent.click(await screen.findByRole('option', { name: new RegExp(`^${name}`) }));
}

export async function fillRequiredFields() {
  await userEvent.type(screen.getByLabelText('Sample code'), 'S-001');
  await userEvent.type(screen.getByLabelText('Sample time (h)'), '24');
  await openAnalytes();
  await chooseAnalyte('Glucose');
  await userEvent.type(screen.getByLabelText('Value'), '4.2');
}

export async function chooseUnit(name: string): Promise<void> {
  await userEvent.click(screen.getByLabelText('Unit'));
  await userEvent.click(await screen.findByRole('option', { name }));
}

export async function save(): Promise<void> {
  await userEvent.click(screen.getByRole('button', { name: 'Save assay result' }));
}

export function expectAssayPosted(body: unknown): void {
  expect(assayResultsAPI.create).toHaveBeenCalledWith(SAMPLE_ID, body, expect.any(String));
}

/** Lets Radix's Select open under jsdom. */
export function stubPointerCapture(): void {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
}

/** Serves the catalogue and answers both commands with receipts. */
export function serveCommands(): void {
  vi.mocked(metricsAPI.list).mockResolvedValue(metricsResponse);
  vi.mocked(unitsAPI.list).mockResolvedValue(unitsResponse);
  vi.mocked(samplesAPI.create).mockResolvedValue(
    commandReceipt('sample.create', 'sample', SAMPLE_ID, '8')
  );
  vi.mocked(assayResultsAPI.create).mockResolvedValue(
    commandReceipt(
      'assay_result.create',
      'assay_result',
      'ffffffff-ffff-ffff-ffff-ffffffffffff',
      '9'
    )
  );
}
