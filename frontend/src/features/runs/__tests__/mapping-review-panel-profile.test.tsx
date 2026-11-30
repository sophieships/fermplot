import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { metricMapping as mapping } from '@/lib/api/endpoints/__tests__/curation-fixtures';
import { MappingReviewPanel } from '../components/mapping-review-panel';
import { renderWithProviders as render } from './test-utils';

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { role: 'technician' } },
  }),
}));

vi.mock(
  '@/lib/api/endpoints/metric-mappings',
  () =>
    ({
      metricMappingsAPI: {
        listForRun: vi.fn(),
        confirm: vi.fn(),
        update: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metric-mappings')>
);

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
import { type MetricMapping, metricMappingsAPI } from '@/lib/api/endpoints/metric-mappings';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { unitsAPI } from '@/lib/api/endpoints/units';

const GRAMS_PER_LITRE = '22222222-2222-2222-2222-222222222222';

function metric(code: string, displayName: string) {
  return metricFixture(code, displayName, {
    default_unit_id: code === 'glucose' ? GRAMS_PER_LITRE : null,
  });
}

const plateReader = {
  id: '77777777-7777-7777-7777-777777777777',
  name: 'Plate reader',
  revision: { id: '88888888-8888-8888-8888-888888888888', revision_number: 2 },
};

const glucose = {
  ...mapping,
  id: 'bbbbbbbb-bbbb-bbbb-bbbb-000000000001',
  original_column: 'GLC',
  current_metric: { ...mapping.current_metric, code: 'glucose', display_name: 'Glucose' },
  resolution_method: 'profile',
  confidence: 100,
  source_profile: plateReader,
} satisfies MetricMapping;

const setpoint: MetricMapping = {
  ...mapping,
  id: 'bbbbbbbb-bbbb-bbbb-bbbb-000000000002',
  original_column: 'Temp SP',
  current_metric: null,
  unit: null,
  unit_resolution: 'absent',
  resolution_method: 'profile',
  source_profile: plateReader,
};

function listing(...mappings: MetricMapping[]) {
  return { mappings, total: mappings.length, limit: 100, offset: 0, has_more: false };
}

function row(column: string): HTMLElement {
  return screen.getByRole('row', { name: new RegExp(`^${column}`) });
}

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

describe('MappingReviewPanel profile-bound mappings', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(metricsAPI.list).mockResolvedValue({
      metrics: [metric('glucose', 'Glucose'), metric('ethanol', 'Ethanol')],
      total: 2,
    });
    vi.mocked(metricsAPI.get).mockImplementation(async (code) => metric(code, code));
    vi.mocked(unitsAPI.list).mockResolvedValue([
      unitFixture({
        id: GRAMS_PER_LITRE,
        symbol: 'g/L',
        name: 'grams per liter',
        unit_type: 'concentration',
        base_unit_id: null,
      }),
      unitFixture({
        id: '33333333-3333-3333-3333-333333333333',
        symbol: 'mg/L',
        name: 'milligrams per liter',
        unit_type: 'concentration',
        base_unit_id: GRAMS_PER_LITRE,
      }),
    ]);
  });

  it('names the profile revision instead of Confirm and still offers Confirm on a resolver mapping', async () => {
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue(listing(glucose, setpoint, mapping));

    render(<MappingReviewPanel runId={mapping.run_id} />);

    expect(await screen.findByText('GLC')).toBeInTheDocument();
    for (const column of ['GLC', 'Temp SP']) {
      expect(within(row(column)).getByText('From Plate reader, revision 2')).toBeInTheDocument();
      expect(
        within(row(column)).queryByRole('button', { name: 'Confirm' })
      ).not.toBeInTheDocument();
    }
    expect(screen.queryByText('Needs mapping')).not.toBeInTheDocument();
    expect(within(row('OD 600')).getByRole('button', { name: 'Confirm' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Confirm' })).toHaveLength(1);
  });

  it('offers no Confirm on a profile mapping whose newer rule waits for a reprocess', async () => {
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue(
      listing({ ...glucose, source_profile: null })
    );

    render(<MappingReviewPanel runId={mapping.run_id} />);

    expect(await screen.findByText('GLC')).toBeInTheDocument();
    expect(screen.queryByText(/^From /)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument();
  });

  it('offers Confirm and reprocess for another unit, never for the unit the rule gives', async () => {
    const user = userEvent.setup();
    const grams = {
      id: GRAMS_PER_LITRE,
      symbol: 'g/L',
      name: 'grams per liter',
      unit_type: 'concentration',
    };
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue(listing({ ...glucose, unit: grams }));

    render(<MappingReviewPanel runId={mapping.run_id} />);

    await user.click(await screen.findByRole('combobox', { name: 'Unit for GLC' }));
    await user.click(await screen.findByRole('option', { name: /^g\/L/ }));
    expect(screen.queryByRole('button', { name: 'Confirm and reprocess' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('combobox', { name: 'Unit for GLC' }));
    await user.click(await screen.findByRole('option', { name: /^mg\/L/ }));
    expect(screen.getByRole('button', { name: 'Confirm and reprocess' })).toBeInTheDocument();
  });

  it('keeps the metric and unit pickers and pins the mapping when its metric changes', async () => {
    const user = userEvent.setup();
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue(listing(glucose));
    vi.mocked(metricMappingsAPI.update).mockResolvedValue({
      ...glucose,
      current_metric: { ...glucose.current_metric, code: 'ethanol', display_name: 'Ethanol' },
      resolution_method: 'manual',
      source_profile: null,
    });

    render(<MappingReviewPanel runId={mapping.run_id} />);

    expect(await screen.findByRole('combobox', { name: 'Unit for GLC' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Metric for GLC' }));
    await user.click(await screen.findByRole('option', { name: /^Ethanol/ }));

    expect(metricMappingsAPI.update).toHaveBeenCalledWith(
      glucose.id,
      { measurement_type_code: 'ethanol' },
      expect.any(String)
    );
    expect(await screen.findByRole('button', { name: 'Confirm' })).toBeInTheDocument();
    expect(screen.queryByText('From Plate reader, revision 2')).not.toBeInTheDocument();
  });
});
