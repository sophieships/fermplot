import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render as renderElement, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { makeSample } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { APIError } from '@/lib/api/errors';
import { AssayEntryForm } from '../assay-entry-form';

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
);

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace' }),
}));

vi.mock(
  '@/lib/api/endpoints/units',
  () =>
    ({
      unitsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/units')>
);

vi.mock(
  '@/lib/api/endpoints/samples',
  () =>
    ({
      samplesAPI: { create: vi.fn() },
      assayResultsAPI: { create: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/samples')>
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { commandReceipt } from '@/__tests__/command-receipt';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';
import { unitsAPI } from '@/lib/api/endpoints/units';

const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';
const SAMPLE_ID = 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb';

const GRAMS_PER_LITRE_ID = 'cccccccc-cccc-cccc-cccc-cccccccccccc';

const unitsResponse = [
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

function render(element: ReactElement) {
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

async function openAnalytes(): Promise<void> {
  await userEvent.click(screen.getByLabelText('Analyte'));
  await screen.findByRole('option', { name: /^Glucose/ });
}

async function chooseAnalyte(name: string): Promise<void> {
  await userEvent.click(await screen.findByRole('option', { name: new RegExp(`^${name}`) }));
}

function catalogueMetric(code: string, displayName: string, alternativeNames: string[] = []) {
  return metricFixture(code, displayName, {
    id: `metric-${code}`,
    alternative_names: alternativeNames,
    measurement_category: 'offline_assay',
    is_timeseries: false,
  });
}

// 200 metrics sort before Optical Density, so it is the 201st and on no first page.
const largeCatalogue = [
  ...Array.from({ length: 200 }, (_, index) =>
    catalogueMetric(`analyte_${index + 1}`, `Analyte ${String(index + 1).padStart(3, '0')}`)
  ),
  catalogueMetric('optical_density', 'Optical Density', ['OD600', 'OD 600']),
];

function serveLargeCatalogue(): void {
  vi.mocked(metricsAPI.list).mockImplementation(async (params) => {
    const needle = params?.search?.toLowerCase() ?? '';
    const matches = largeCatalogue.filter((metric) =>
      [metric.display_name, metric.code, ...metric.alternative_names].some((name) =>
        name.toLowerCase().includes(needle)
      )
    );
    const offset = params?.offset ?? 0;
    return {
      total: matches.length,
      metrics: matches.slice(offset, offset + (params?.limit ?? 50)),
    };
  });
}

async function fillRequiredFields() {
  await userEvent.type(screen.getByLabelText('Sample code'), 'S-001');
  await userEvent.type(screen.getByLabelText('Sample time (h)'), '24');
  await openAnalytes();
  await chooseAnalyte('Glucose');
  await userEvent.type(screen.getByLabelText('Value'), '4.2');
}

async function chooseUnit(name: string): Promise<void> {
  await userEvent.click(screen.getByLabelText('Unit'));
  await userEvent.click(await screen.findByRole('option', { name }));
}

async function save(): Promise<void> {
  await userEvent.click(screen.getByRole('button', { name: 'Save assay result' }));
}

function expectAssayPosted(body: unknown): void {
  expect(assayResultsAPI.create).toHaveBeenCalledWith(SAMPLE_ID, body, expect.any(String));
}

beforeAll(() => {
  // Radix's Select needs these to open under jsdom.
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => vi.unstubAllGlobals());

describe('AssayEntryForm', () => {
  beforeEach(() => {
    vi.clearAllMocks();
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
  });

  it('finds a metric past the first page by typing its name', async () => {
    serveLargeCatalogue();
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await userEvent.click(screen.getByLabelText('Analyte'));
    expect(await screen.findAllByRole('option')).toHaveLength(50);
    expect(screen.queryByRole('option', { name: /^Optical Density/ })).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Search metrics'), 'optical');
    await chooseAnalyte('Optical Density');

    expect(screen.getByLabelText('Analyte')).toHaveTextContent('Optical Density');
    expect(metricsAPI.list).not.toHaveBeenCalledWith(
      expect.objectContaining({ limit: 200 }),
      expect.anything()
    );
  });

  it('pages the settled search and announces the highlighted analyte', async () => {
    serveLargeCatalogue();
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await userEvent.click(screen.getByLabelText('Analyte'));
    expect(await screen.findAllByRole('option')).toHaveLength(50);
    const search = screen.getByLabelText('Search metrics');
    await userEvent.type(search, 'od6');
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
    await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(1));
    expect(screen.queryByRole('navigation', { name: 'Metric pages' })).not.toBeInTheDocument();

    await userEvent.clear(search);
    await userEvent.type(search, 'analyte');
    await waitFor(() => expect(screen.getByRole('button', { name: 'Next' })).toBeEnabled());
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByRole('option', { name: /^Analyte 051/ })).toBeInTheDocument();
    expect(metricsAPI.list).toHaveBeenLastCalledWith(
      expect.objectContaining({ search: 'analyte', offset: 50 }),
      expect.anything()
    );

    search.focus();
    await userEvent.keyboard('{ArrowDown}');
    const active = search.getAttribute('aria-activedescendant');
    expect(active && document.getElementById(active)).toHaveAccessibleName(/^Analyte 052/);
  });

  it('finds a metric by an alternative name and posts its code', async () => {
    serveLargeCatalogue();
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await userEvent.type(screen.getByLabelText('Sample code'), 'S-004');
    await userEvent.type(screen.getByLabelText('Sample time (h)'), '12');
    await userEvent.click(screen.getByLabelText('Analyte'));
    await userEvent.type(screen.getByLabelText('Search metrics'), 'OD600');
    await waitFor(() =>
      expect(metricsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ search: 'OD600', offset: 0 }),
        expect.anything()
      )
    );
    await chooseAnalyte('Optical Density');
    await userEvent.type(screen.getByLabelText('Value'), '3.1');
    await chooseUnit('1');
    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(1));
    expectAssayPosted({
      measurement_type_code: 'optical_density',
      unit_symbol: '1',
      value_numeric: 3.1,
      quality: 'good',
    });
  });

  it('posts a time-series metric code when one is chosen', async () => {
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await userEvent.type(screen.getByLabelText('Sample code'), 'S-002');
    await userEvent.type(screen.getByLabelText('Sample time (h)'), '6');
    await openAnalytes();
    await chooseAnalyte('Dissolved Oxygen');
    await userEvent.type(screen.getByLabelText('Value'), '41');
    await chooseUnit('%');
    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(1));
    expectAssayPosted({
      measurement_type_code: 'do_percent',
      unit_symbol: '%',
      value_numeric: 41,
      quality: 'good',
    });
  });

  it('defaults the unit to the analyte canonical unit and lists the catalogue', async () => {
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await openAnalytes();
    await chooseAnalyte('Glucose');

    expect(screen.getByLabelText('Unit')).toHaveTextContent('g/L');
    await userEvent.click(screen.getByLabelText('Unit'));
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      '%',
      '1',
      'g/L (canonical)',
    ]);
  });

  it('reports a failed unit catalogue and loads it on retry', async () => {
    vi.mocked(unitsAPI.list)
      .mockRejectedValueOnce(new Error('units offline'))
      .mockResolvedValueOnce(unitsResponse);
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    expect(await screen.findByText(/Units did not load: units offline/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await openAnalytes();
    await chooseAnalyte('Glucose');

    await waitFor(() => expect(screen.getByLabelText('Unit')).toHaveTextContent('g/L'));
    expect(screen.queryByText(/Units did not load/)).not.toBeInTheDocument();
  });

  it('drops a chosen unit when the analyte changes', async () => {
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await openAnalytes();
    await chooseAnalyte('Glucose');
    await chooseUnit('1');
    expect(screen.getByLabelText('Unit')).toHaveTextContent('1');

    await openAnalytes();
    await chooseAnalyte('Dissolved Oxygen');
    await userEvent.type(screen.getByLabelText('Sample code'), 'S-003');
    await userEvent.type(screen.getByLabelText('Sample time (h)'), '6');
    await userEvent.type(screen.getByLabelText('Value'), '41');
    await save();

    expect(await screen.findByText('Select a unit.')).toBeInTheDocument();
    expect(assayResultsAPI.create).not.toHaveBeenCalled();
  });

  it('creates a sample then posts the assay result and refreshes', async () => {
    const onCreated = vi.fn();
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={onCreated} />);

    await fillRequiredFields();
    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(1));
    expect(samplesAPI.create).toHaveBeenCalledWith(
      RUN_ID,
      {
        sample_code: 'S-001',
        sample_time_hours: 24,
        time_source: 'manual',
        source_type: 'manual',
      },
      expect.any(String)
    );
    expectAssayPosted({
      measurement_type_code: 'glucose',
      unit_symbol: 'g/L',
      value_numeric: 4.2,
      quality: 'good',
    });
    const [, , sampleKey] = vi.mocked(samplesAPI.create).mock.calls[0];
    const [, , assayKey] = vi.mocked(assayResultsAPI.create).mock.calls[0];
    expect(sampleKey).not.toBe(assayKey);
    expect(onCreated).toHaveBeenCalledWith('9');
  });

  it('rejects an unexpected sample receipt kind and reuses the key on retry', async () => {
    const { samplesAPI: actualSamples } = await vi.importActual<
      typeof import('@/lib/api/endpoints/samples')
    >('@/lib/api/endpoints/samples');
    vi.mocked(samplesAPI.create)
      .mockImplementationOnce(actualSamples.create)
      .mockImplementationOnce(actualSamples.create);
    const fetch = vi
      .fn<typeof globalThis.fetch>()
      .mockResolvedValueOnce(jsonResponse(commandReceipt('sample.create', 'run', RUN_ID)))
      .mockResolvedValueOnce(
        jsonResponse(commandReceipt('sample.create', 'sample', SAMPLE_ID, '8'))
      );
    vi.stubGlobal('fetch', fetch);
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await fillRequiredFields();
    await save();

    expect(
      await screen.findByText(
        'The result could not be confirmed. Retry to recover the same command; it will not be applied twice.'
      )
    ).toBeInTheDocument();
    expect(assayResultsAPI.create).not.toHaveBeenCalled();

    await save();

    expect(await screen.findByText('Assay result saved.')).toBeInTheDocument();
    const keys = fetch.mock.calls.map(([, init]) =>
      new Headers(init?.headers).get('Idempotency-Key')
    );
    expect(keys[0]).toEqual(expect.any(String));
    expect(keys[1]).toBe(keys[0]);
  });

  it('reuses an existing sample with the same code instead of creating one', async () => {
    const existing = makeSample({
      id: SAMPLE_ID,
      run_id: RUN_ID,
      sample_code: 'S-001',
      sample_time_hours: 24,
      time_source: 'manual',
      created_at: '2026-06-01T00:00:00Z',
      updated_at: '2026-06-01T00:00:00Z',
    });
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[existing]} onCreated={vi.fn()} />);

    await fillRequiredFields();
    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(1));
    expect(samplesAPI.create).not.toHaveBeenCalled();
    expectAssayPosted(expect.any(Object));
  });

  it('keeps a created sample when its assay is refused and retries without recreating it', async () => {
    vi.mocked(assayResultsAPI.create).mockRejectedValueOnce(
      new APIError(422, 'Unprocessable Entity', {
        detail: { code: 'assay_unit_incompatible', message: 'Unit RPM is not a concentration' },
      })
    );
    const onCreated = vi.fn();
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={onCreated} />);

    await fillRequiredFields();
    await save();
    expect(await screen.findByText('Unit RPM is not a concentration')).toBeInTheDocument();
    expect(onCreated).not.toHaveBeenCalled();

    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(2));
    expect(samplesAPI.create).toHaveBeenCalledTimes(1);
    expectAssayPosted(expect.any(Object));
    expect(await screen.findByText('Assay result saved.')).toBeInTheDocument();
    expect(onCreated).toHaveBeenCalledWith('9');
  });

  it('names the technician role when the workspace refuses the entry', async () => {
    vi.mocked(samplesAPI.create).mockRejectedValueOnce(
      new APIError(403, 'Forbidden', { detail: { code: 'workspace_permission_denied' } })
    );
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await fillRequiredFields();
    await save();

    expect(
      await screen.findByText('Entering assay results needs the technician role in this workspace.')
    ).toBeInTheDocument();
    expect(assayResultsAPI.create).not.toHaveBeenCalled();
  });

  it('surfaces validation errors without calling the API', async () => {
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await save();

    expect(await screen.findByText('Sample code is required.')).toBeInTheDocument();
    expect(samplesAPI.create).not.toHaveBeenCalled();
    expect(assayResultsAPI.create).not.toHaveBeenCalled();
  });

  it('rejects a non-positive dilution factor before calling the API', async () => {
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await fillRequiredFields();
    await userEvent.type(screen.getByLabelText('Dilution factor (optional)'), '0');
    await save();

    expect(
      await screen.findByText('Dilution factor must be a positive number.')
    ).toBeInTheDocument();
    expect(assayResultsAPI.create).not.toHaveBeenCalled();
  });

  it('includes optional fields in the assay-result payload', async () => {
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await fillRequiredFields();
    await userEvent.type(screen.getByLabelText('Method (optional)'), 'HPLC');
    await userEvent.type(screen.getByLabelText('Preparation (optional)'), '1:10');
    await userEvent.type(screen.getByLabelText('Dilution factor (optional)'), '10');
    await userEvent.type(screen.getByLabelText('Deviation note (optional)'), 'late draw');
    await save();

    await waitFor(() => expect(assayResultsAPI.create).toHaveBeenCalledTimes(1));
    expectAssayPosted({
      measurement_type_code: 'glucose',
      unit_symbol: 'g/L',
      value_numeric: 4.2,
      quality: 'good',
      method: 'HPLC',
      preparation: '1:10',
      dilution_factor: 10,
      note: 'late draw',
    });
  });

  it('surfaces API failures and does not report success', async () => {
    vi.mocked(assayResultsAPI.create).mockRejectedValueOnce(
      new APIError(409, 'Conflict', {
        detail: { code: 'sample_code_exists', message: 'backend boom' },
      })
    );
    const onCreated = vi.fn();
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={onCreated} />);

    await fillRequiredFields();
    await save();

    expect(await screen.findByText('backend boom')).toBeInTheDocument();
    expect(onCreated).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Save assay result' })).not.toBeDisabled();
  });

  it('clears value fields but keeps the sample after a successful save', async () => {
    render(<AssayEntryForm runId={RUN_ID} existingSamples={[]} onCreated={vi.fn()} />);

    await fillRequiredFields();
    await save();

    expect(await screen.findByText('Assay result saved.')).toBeInTheDocument();
    expect(screen.getByLabelText('Value')).toHaveValue(null);
    expect(screen.getByLabelText('Sample code')).toHaveValue('S-001');
  });
});
