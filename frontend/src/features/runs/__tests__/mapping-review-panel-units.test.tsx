import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import {
  gasFlowUnits,
  metricMapping as mapping,
  renderWithProviders as render,
} from '@/__tests__/test-utils';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { MappingReviewPanel } from '../components/mapping-review-panel';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { role: 'technician' } },
  }),
}));

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: vi.fn(), get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);

vi.mock(
  '@/lib/api/endpoints/units',
  () =>
    ({ unitsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/units')
    >
);

vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({ ingestionsAPI: { reprocess: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);

import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { unitsAPI } from '@/lib/api/endpoints/units';

const GRAMS_PER_LITRE = '22222222-2222-2222-2222-222222222222';
const MILLIGRAMS_PER_LITRE = '33333333-3333-3333-3333-333333333333';
const PERCENT = '44444444-4444-4444-8444-444444444444';
const COLUMN = mapping.original_column;
const page = { total: 1, limit: 100, offset: 0, has_more: false };
const mockFetch = vi.fn<typeof fetch>();

function metric(
  id: string,
  code: string,
  displayName: string,
  defaultUnitId: string | null = null
) {
  return metricFixture(code, displayName, { id, default_unit_id: defaultUnitId });
}

const od600 = metric('ffffffff-ffff-ffff-ffff-ffffffffffff', 'od_600', 'OD 600');
const glucose = metric(
  '55555555-5555-5555-8555-555555555555',
  'glucose',
  'Glucose',
  GRAMS_PER_LITRE
);

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

describe('MappingReviewPanel unit choice', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockFetch.mockReset();
    vi.stubGlobal('fetch', mockFetch);
    vi.mocked(metricsAPI.list).mockResolvedValue({
      metrics: [od600, glucose],
      total: 2,
    });
    vi.mocked(metricsAPI.get).mockImplementation(async (code) =>
      code === 'glucose' ? glucose : od600
    );
    vi.mocked(unitsAPI.list).mockResolvedValue([
      unitFixture({
        id: GRAMS_PER_LITRE,
        symbol: 'g/L',
        name: 'grams per liter',
        unit_type: 'concentration',
        base_unit_id: null,
      }),
      unitFixture({
        id: MILLIGRAMS_PER_LITRE,
        symbol: 'mg/L',
        name: 'milligrams per liter',
        unit_type: 'concentration',
        base_unit_id: GRAMS_PER_LITRE,
      }),
      unitFixture({
        id: PERCENT,
        symbol: '%',
        name: 'percent',
        unit_type: 'dimensionless',
        base_unit_id: null,
      }),
    ]);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('shows an unknown method without confirmation controls', async () => {
    mockFetch.mockResolvedValueOnce(
      jsonResponse({ ...page, mappings: [{ ...mapping, resolution_method: 'rules_v2' }] })
    );
    await render(<MappingReviewPanel runId={mapping.run_id} />);

    const method = await screen.findByRole('cell', { name: 'Unknown resolution method' });
    const row = within(method.closest('tr')!);
    expect(row.getByRole('cell', { name: 'Unknown' })).toBeInTheDocument();
    expect(row.queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument();
    expect(row.queryByRole('button', { name: 'Confirm and reprocess' })).not.toBeInTheDocument();
    expect(row.queryByRole('combobox', { name: 'Unit for OD 600 (AU)' })).not.toBeInTheDocument();
  });

  it('drops a unit chosen for the previous metric when the metric changes', async () => {
    const user = userEvent.setup();
    mockFetch
      .mockResolvedValueOnce(jsonResponse({ ...page, mappings: [mapping] }))
      .mockResolvedValueOnce(
        jsonResponse({
          ...mapping,
          current_metric: { ...glucose, version: 1 },
          resolution_method: 'manual',
        })
      );
    await render(<MappingReviewPanel runId={mapping.run_id} />);

    await user.click(await screen.findByRole('combobox', { name: `Unit for ${COLUMN}` }));
    expect((await screen.findAllByRole('option')).map((option) => option.textContent)).toEqual([
      'g/L (grams per liter)',
      'mg/L (milligrams per liter)',
      '% (percent)',
    ]);
    await user.click(screen.getByRole('option', { name: '% (percent)' }));
    expect(screen.getByRole('button', { name: 'Confirm and reprocess' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: `Metric for ${COLUMN}` }));
    await user.click(await screen.findByRole('option', { name: /^Glucose/ }));

    expect(await screen.findByText('glucose')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Confirm and reprocess' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('combobox', { name: `Unit for ${COLUMN}` }));
    expect((await screen.findAllByRole('option')).map((option) => option.textContent)).toEqual([
      'g/L (grams per liter)',
      'mg/L (milligrams per liter)',
    ]);
  });

  it('offers only the hourly mapping units after loading and reassigning the metric', async () => {
    const user = userEvent.setup();
    const [root, hourly] = gasFlowUnits;
    const airflow = metric(
      '66666666-6666-6666-8666-666666666666',
      'airflow_lpm',
      'Air Flow',
      root.id
    );
    const oxygen = metric(
      '77777777-7777-7777-8777-777777777777',
      'o2_flow',
      'Oxygen Flow',
      root.id
    );
    vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [airflow, oxygen], total: 2 });
    vi.mocked(metricsAPI.get).mockImplementation(async (code) =>
      code === 'o2_flow' ? oxygen : airflow
    );
    vi.mocked(unitsAPI.list).mockResolvedValue(gasFlowUnits);
    const column = 'Air Flow [sL/h]';
    const row = {
      ...mapping,
      original_column: column,
      current_metric: { ...airflow, version: 1 },
      unit: null,
      unit_resolution: 'explicit_unresolved',
      unit_symbol_raw: 'sL/h',
      admissible_unit_ids: [root.id, hourly.id],
      source_data_context: { ...mapping.source_data_context, unit_raw_values: ['sL/h'] },
    };
    mockFetch
      .mockResolvedValueOnce(jsonResponse({ ...page, mappings: [row] }))
      .mockResolvedValueOnce(
        jsonResponse({
          ...row,
          current_metric: { ...oxygen, version: 1 },
          resolution_method: 'manual',
        })
      );
    await render(<MappingReviewPanel runId={mapping.run_id} />);

    const expected = ['mol/h (molar flow)', 'SL/h 20°C 1 atm (hourly reference)'];
    await user.click(await screen.findByRole('combobox', { name: `Unit for ${column}` }));
    expect((await screen.findAllByRole('option')).map((option) => option.textContent)).toEqual(
      expected
    );
    await user.keyboard('{Escape}');

    await user.click(screen.getByRole('button', { name: `Metric for ${column}` }));
    await user.click(await screen.findByRole('option', { name: /^Oxygen Flow/ }));
    expect(await screen.findByText('o2_flow')).toBeInTheDocument();
    const [url, request] = mockFetch.mock.calls[1];
    expect(requestUrl(url).path).toBe(`/api/metric-mappings/${mapping.id}`);
    expect(request?.method).toBe('PATCH');
    expect(JSON.parse(String(request?.body))).toEqual({ measurement_type_code: 'o2_flow' });
    await user.click(await screen.findByRole('combobox', { name: `Unit for ${column}` }));
    expect((await screen.findAllByRole('option')).map((option) => option.textContent)).toEqual(
      expected
    );
  });
});
