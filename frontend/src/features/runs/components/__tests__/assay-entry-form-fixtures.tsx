import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { type ComponentProps } from 'react';
import { afterAll, beforeAll, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { AssayResultRead, SampleRead } from '@/lib/api/endpoints/samples';
import { AssayEntryForm } from '../assay-entry-form';
import { AssaysTab } from '../assays-tab';

export const SAMPLES = '/api/runs/{run_id}/samples';
export const RESULTS = '/api/runs/{run_id}/assay-results';
export const SAMPLE_RESULTS = '/api/samples/{sample_id}/assay-results';
export const RESULT_CORRECTIONS = '/api/assay-results/{result_id}/corrections';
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

/**
 * Sets the reader's time zone for the calling file. formatTimestamp keeps each formatter in the
 * zone it was built in, so this has to run before the file's first render.
 */
export function pinReaderZone(): void {
  const hostZone = process.env.TZ;
  beforeAll(() => {
    process.env.TZ = 'America/New_York';
  });
  afterAll(() => {
    if (hostZone === undefined) delete process.env.TZ;
    else process.env.TZ = hostZone;
  });
}

export async function renderForm(
  props: Partial<ComponentProps<typeof AssayEntryForm>> = {},
  role: TestUser['role'] = 'technician'
) {
  const onCreated = vi.fn();
  await renderApp(
    <AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={onCreated} {...props} />,
    { auth: { role } }
  );
  return onCreated;
}

export async function renderAssays(role: TestUser['role'] = 'technician') {
  const onAssaysChanged = vi.fn();
  const view = await renderApp(<AssaysTab runId={RUN_ID} onAssaysChanged={onAssaysChanged} />, {
    auth: { role },
  });
  return { ...view, onAssaysChanged };
}

interface PageOptions {
  total?: number;
  /** Where the next page starts. Without it this page is the last. */
  next?: string;
}
const page = (count: number, { total = count, next }: PageOptions) => ({
  total,
  limit: 500,
  offset: 0,
  has_more: next !== undefined,
  next_cursor: next ?? null,
});
export const samplePage = (samples: SampleRead[], options: PageOptions = {}) => ({
  ...page(samples.length, options),
  samples,
});
export const resultPage = (results: AssayResultRead[], options: PageOptions = {}) => ({
  ...page(results.length, options),
  assay_results: results,
});

const metricsResponse = {
  total: 3,
  limit: 50,
  offset: 0,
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
  // Matches the locked field of an existing sample too, where typing changes nothing.
  await userEvent.type(screen.getByLabelText(/sample time/i), '24');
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

/** The sample and body of the last assay result sent. */
export function assayPosted(api: ApiFetchStub) {
  const { pathParams, body } = api.lastRequest('post', SAMPLE_RESULTS);
  return [pathParams.sample_id, body];
}

export const assayReceipt = (revision: string) =>
  commandReceipt(
    'assay_result.create',
    'assay_result',
    'ffffffff-ffff-ffff-ffff-ffffffffffff',
    revision
  );

/** Serves an empty run and the catalogue, and answers both commands with receipts. */
export function serveCommands(): ApiFetchStub {
  const api = stubApiFetch();
  api.on('get', '/api/metrics', metricsResponse);
  api.on('get', '/api/units', unitsResponse);
  api.on('get', SAMPLES, samplePage([]));
  api.on('get', RESULTS, resultPage([]));
  api.on('post', SAMPLES, commandReceipt('sample.create', 'sample', SAMPLE_ID, '8'));
  api.on('post', SAMPLE_RESULTS, assayReceipt('9'));
  return api;
}
