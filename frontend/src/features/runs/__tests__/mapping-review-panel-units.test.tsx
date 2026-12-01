import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { MappingReviewPanel } from '../components/mapping-review-panel';
import { metricMapping as mapping, renderWithProviders as render } from './test-utils';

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
const MILLIGRAMS_PER_LITRE = '33333333-3333-3333-3333-333333333333';
const PERCENT = '44444444-4444-4444-8444-444444444444';
const COLUMN = mapping.original_column;

function metric(code: string, displayName: string) {
  return metricFixture(code, displayName, {
    default_unit_id: code === 'glucose' ? GRAMS_PER_LITRE : null,
  });
}

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

describe('MappingReviewPanel unit choice', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(metricsAPI.list).mockResolvedValue({
      metrics: [metric('od_600', 'OD 600'), metric('glucose', 'Glucose')],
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
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue({
      mappings: [mapping],
      total: 1,
      limit: 100,
      offset: 0,
      has_more: false,
    });
  });

  it('shows an unknown method without confirmation controls', async () => {
    vi.mocked(metricMappingsAPI.listForRun).mockResolvedValue({
      mappings: [
        { ...mapping, resolution_method: 'rules_v2' as MetricMapping['resolution_method'] },
      ],
      total: 1,
      limit: 100,
      offset: 0,
      has_more: false,
    });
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
    vi.mocked(metricMappingsAPI.update).mockResolvedValue({
      ...mapping,
      current_metric: {
        ...mapping.current_metric,
        id: 'id-glucose',
        code: 'glucose',
        display_name: 'Glucose',
      },
      resolution_method: 'manual',
    });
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
});
